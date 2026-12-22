"""Publish, unpublish and restore (ADR 0086 §6).

One publication is one transaction and one ``snapshot_seq``: rights, the reviewed
revision and every field are checked, then the pointers move together. The base row is
locked first, so publications of a base never interleave.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.draft_saving import arrived_via, save_into_draft
from core.application.knowledge_base.drafts import known_card_keys, require_open, visible_draft
from core.application.knowledge_base.indexing import index_card
from core.application.knowledge_base.models import (
    Card,
    FieldError,
    card_from_row,
    conflict,
    file_references,
    is_uuid,
    same_card,
    validate_card,
    validation_failed,
)
from core.application.knowledge_base.proposals import (
    stored_proposals,
    unconfirmed,
    with_proposed,
)
from core.application.knowledge_base.relation_kinds import KindSet, open_kinds
from core.application.knowledge_base.schema import TypeSet, publication_problems
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import SYSTEM_PREFIX, standard_problems
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext


@dataclass(frozen=True, slots=True)
class Publication:
    base_id: str
    snapshot_seq: int
    draft_id: str | None
    #: The published cards: ID, revision, and whether it was new, changed or unchanged.
    cards: tuple[dict[str, Any], ...]


def card_not_found() -> ServiceNotFoundError:
    message = "Card not found"
    return ServiceNotFoundError(
        message, payload={"error": message, "code": "knowledge_card_not_found"}
    )


def _write_revision(
    storage: KnowledgeStorage,
    base: Row,
    types: TypeSet,
    seq: int,
    *,
    card_id: str,
    card_key: str,
    revision: int,
    owner_user_id: str | None,
    card: Card,
    author: str,
    publisher: str,
    via: str,
) -> None:
    content = card.content()
    storage.close_revision(card_id, seq)
    storage.upsert_card(
        {
            "id": card_id,
            "base_id": base["id"],
            "account_id": base["account_id"],
            "card_key": card_key,
            "owner_user_id": owner_user_id,
            "revision": revision,
            "created_by": author,
        }
    )
    storage.insert_revision(
        {
            "card_id": card_id,
            "revision": revision,
            "base_id": base["id"],
            "content_jsonb": content,
            "type_id": card.type_id or None,
            "fields_jsonb": card.fields,
            "standard_jsonb": card.standard,
            "content_hash": card.content_hash(),
            "published_from": seq,
            "author": author,
            "published_by": publisher,
            "arrived_via": via,
        }
    )
    storage.set_revision_files(card_id, revision, file_references(content["sources"]))
    index_card(
        storage,
        base_id=str(base["id"]),
        language=str(base["language"]),
        card_id=card_id,
        card_key=card_key,
        revision=revision,
        content=content,
        card_type=types.get(card.type_id),
        fields=card.fields,
        standard=card.standard,
    )


def _move_sources(storage: KnowledgeStorage, row: Row, published: Row) -> None:
    """A newer original left the card as it was: its reference moves, with no new revision."""
    sources = row["content_jsonb"].get("sources") or []
    if sources == (published["content_jsonb"].get("sources") or []):
        return
    storage.move_sources(row["card_id"], int(published["revision"]), sources)
    storage.set_revision_files(row["card_id"], int(published["revision"]), file_references(sources))


def _described_system(
    storage: KnowledgeStorage, base: Row, rows: Sequence[Row]
) -> list[FieldError]:
    """Described cards belong to one system, which is published before or with them."""
    described = [row for row in rows if row["standard_jsonb"]]
    if not described:
        return []
    current = storage.system_card(str(base["id"]))
    systems = {str(row["card_key"]) for row in described if row["standard_jsonb"].get("manifest")}
    systems |= {str(current["card_key"])} if current else set()
    if len(systems) == 1:
        return []
    path = f"cards[{described[0]['card_key']}].standard.manifest"
    if not systems:
        message = f"The card {SYSTEM_PREFIX}name, which says what was studied, is missing"
        return [FieldError(path, "required", message)]
    message = f"A base describes one system, and here are {', '.join(sorted(systems))}"
    return [FieldError(path, "second_system", message)]


def _check_rows(
    storage: KnowledgeStorage,
    base: Row,
    types: TypeSet,
    kinds: KindSet,
    rows: Sequence[Row],
    known: Mapping[str, Row],
) -> None:
    """Refuse the whole draft when any card is incomplete or was overtaken."""
    errors = _described_system(storage, base, rows)
    conflicts: list[dict[str, Any]] = []
    known_keys = known_card_keys(storage, str(base["id"]), rows)
    by_key = storage.cards_by_key(str(base["id"]), {str(row["card_key"]) for row in rows})
    drafted = {str(row["card_id"]) for row in rows}
    linked = {
        str(item["card_id"]) for row in rows for item in row["content_jsonb"].get("relations") or ()
    }
    targets = storage.cards_by_id(str(base["account_id"]), linked - drafted)
    for row in rows:
        path = f"cards[{row['card_key']}]"
        problems = validate_card(card_from_row(row), publishing=True)
        problems += publication_problems(types.get(row["type_id"]), row["fields_jsonb"])
        problems += unconfirmed(row, kinds)
        problems += standard_problems(row, known_keys)
        errors += [error.under(path) for error in problems]
        for index, item in enumerate(row["content_jsonb"].get("relations") or ()):
            target = targets.get(str(item["card_id"]))
            if item["card_id"] not in drafted and not (target and target["published_revision"]):
                errors.append(
                    FieldError(
                        f"{path}.relations[{index}].card_id",
                        "not_published",
                        "The linked card is not published. Remove the link or publish that card",
                    )
                )
        current = int((known.get(row["card_id"]) or {}).get("published_revision") or 0)
        holder = by_key.get(str(row["card_key"]))
        key_taken = holder is not None and str(holder["id"]) != str(row["card_id"])
        overtaken = current != int(row["base_revision"])
        if overtaken and current:
            # The same text again, as after a lost answer, undoes nothing.
            now = storage.revision(row["card_id"], current)
            overtaken = now is None or not same_card(now, row)
        if key_taken or overtaken:
            conflicts.append(
                {
                    "card_id": row["card_id"],
                    "card_key": row["card_key"],
                    "title": row["content_jsonb"].get("title") or "",
                    "base_revision": row["base_revision"],
                    "published_revision": current,
                    "reason": "key_taken" if key_taken else "newer_publication",
                }
            )
    if conflicts:
        raise conflict(
            "Another publication changed these cards after the draft was made. Review them again",
            "knowledge_card_conflict",
            conflicts=conflicts,
        )
    if errors:
        raise validation_failed(errors, code="knowledge_card_incomplete")


def _publish_draft(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    draft_id: str,
    expected_revision: int,
) -> Publication:
    draft = visible_draft(storage, scope, str(base["id"]), draft_id, lock=True)
    done = storage.publication_of_draft(draft_id)
    if done is not None and int(done["draft_revision"]) == int(expected_revision):
        return Publication(
            str(base["id"]),
            int(done["snapshot_seq"]),
            draft_id,
            tuple(done["result_jsonb"]["cards"]),
        )
    require_open(draft, expected_revision)
    rows = storage.draft_cards(draft_id)
    if not rows:
        raise validation_failed(
            [FieldError("cards", "required", "The draft has no cards")],
            code="knowledge_card_incomplete",
        )
    known = storage.cards_by_id(str(base["account_id"]), {str(row["card_id"]) for row in rows})
    types = TypeSet(storage.types(str(base["id"])))
    kinds = with_proposed(open_kinds(storage, scope, lock="share"), stored_proposals(draft))
    _check_rows(storage, base, types, kinds, rows, known)
    actor = actor_of(scope)
    seq = storage.next_snapshot(str(base["id"]))
    result = []
    for row in rows:
        card = known.get(row["card_id"])
        current = int((card or {}).get("published_revision") or 0)
        before = storage.revision(row["card_id"], current) if current else None
        if before is not None and same_card(before, row):
            if row["owner_user_id"]:
                storage.set_owner(row["card_id"], row["owner_user_id"])
            _move_sources(storage, row, before)
            result.append({"card_id": row["card_id"], "revision": current, "change": "unchanged"})
            continue
        revision = int((card or {}).get("last_revision") or 0) + 1
        _write_revision(
            storage,
            base,
            types,
            seq,
            card_id=row["card_id"],
            card_key=row["card_key"],
            revision=revision,
            # A new card is looked after by whoever wrote it, until someone is named.
            owner_user_id=row["owner_user_id"]
            or (None if card else storage.user_id(str(draft["author"]))),
            card=card_from_row(row),
            author=str(draft["author"]),
            publisher=actor[1],
            via=str(draft["arrived_via"]),
        )
        result.append(
            {
                "card_id": row["card_id"],
                "revision": revision,
                "change": "changed" if before else "new",
            }
        )
    # After every card of the draft exists, so that they may link to one another.
    for row in rows:
        _write_relations(storage, base, row["card_id"], card_from_row(row), str(draft["author"]))
    storage.insert_publication(
        {
            "base_id": base["id"],
            "snapshot_seq": seq,
            "kind": "publish",
            "draft_id": draft_id,
            "draft_revision": draft["revision"],
            "result": {"cards": result},
            "actor": actor[1],
        }
    )
    storage.update_draft(draft_id, {"status": "published"})
    storage.delete_draft_cards(draft_id)
    storage.audit(
        account_id=str(scope.account_id),
        command="publish",
        actor=actor,
        target={"base_id": base["id"], "draft_id": draft_id},
        payload={"snapshot_seq": seq, "cards": result},
    )
    return Publication(str(base["id"]), seq, draft_id, tuple(result))


def _write_relations(
    storage: KnowledgeStorage, base: Row, card_id: str, card: Card, author: str
) -> None:
    storage.replace_relations(
        str(base["account_id"]),
        card_id,
        [(item.kind, item.card) for item in card.relations],
        author,
    )


def publish(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    expected_revision: int,
) -> Publication:
    """Publish exactly the revision that was reviewed. Repeating it changes nothing."""
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.PUBLISH, lock=True)
        return _publish_draft(storage, scope, base, draft_id, expected_revision)


def publish_cards(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    cards: Sequence[Mapping[str, Any]],
    *,
    draft_id: str | None = None,
    expected_revision: int | None = None,
) -> Publication:
    """The one "Publish" button: save what is on the screen and publish that revision."""
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.PUBLISH, lock=True)
        draft = save_into_draft(
            storage,
            scope,
            base,
            cards,
            draft_id=draft_id,
            expected_revision=expected_revision,
            via=arrived_via(scope),
        )
        return _publish_draft(storage, scope, base, draft.draft_id, draft.revision)


def _journal(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    seq: int,
    kind: str,
    card: dict[str, Any],
) -> None:
    actor = actor_of(scope)
    storage.insert_publication(
        {
            "base_id": base["id"],
            "snapshot_seq": seq,
            "kind": kind,
            "result": {"cards": [card]},
            "actor": actor[1],
        }
    )
    storage.audit(
        account_id=str(scope.account_id),
        command=kind,
        actor=actor,
        target={"base_id": base["id"], "card_id": card["card_id"]},
        payload={"snapshot_seq": seq, "revision": card["revision"]},
    )


def unpublish(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str
) -> dict[str, Any]:
    """Hide a card at once, from open lists and old links too. Its history stays."""
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.PUBLISH, lock=True)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None:
            raise card_not_found()
        revision = int(card["last_revision"])
        if card["published_revision"] is not None:
            seq = storage.next_snapshot(base_id)
            storage.close_revision(card_id, seq)
            storage.set_published(card_id, None)
            storage.delete_passages(card_id)
            _journal(
                storage, scope, base, seq, "unpublish", {"card_id": card_id, "revision": revision}
            )
    return {"card_id": card_id, "revision": revision, "status": "unpublished"}


def restore(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    card_id: str,
    revision: int | None = None,
) -> dict[str, Any]:
    """Publish an earlier revision again, as a new one; without a number, the last one."""
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.PUBLISH, lock=True)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None:
            raise card_not_found()
        wanted = int(revision or card["last_revision"])
        if card["published_revision"] == wanted:
            return {"card_id": card_id, "revision": wanted, "status": "published"}
        row = storage.revision(card_id, wanted)
        if row is None:
            raise card_not_found()
        content = card_from_row(row)
        # A card erased or unpublished since then cannot be linked to any more.
        targets = storage.cards_by_id(
            str(scope.account_id), {item.card for item in content.relations}
        )
        content = replace(
            content,
            relations=tuple(
                item
                for item in content.relations
                if (targets.get(item.card) or {}).get("published_revision")
            ),
        )
        number = int(card["last_revision"]) + 1
        seq = storage.next_snapshot(base_id)
        actor = actor_of(scope)[1]
        _write_revision(
            storage,
            base,
            TypeSet(storage.types(base_id)),
            seq,
            card_id=card_id,
            card_key=str(card["card_key"]),
            revision=number,
            owner_user_id=None,
            card=content,
            author=str(row["author"]),
            publisher=actor,
            via="restore",
        )
        _write_relations(storage, base, card_id, content, actor)
        _journal(storage, scope, base, seq, "restore", {"card_id": card_id, "revision": number})
    return {"card_id": card_id, "revision": number, "status": "published"}


__all__ = [
    "Publication",
    "card_not_found",
    "publish",
    "publish_cards",
    "restore",
    "unpublish",
]
