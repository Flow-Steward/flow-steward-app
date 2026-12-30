"""Publish, unpublish and restore (ADR 0086 §6).

One publication is one transaction and one ``snapshot_seq``: rights, the reviewed
revision and every field are checked, then the pointers move together. The base row is
locked first, so publications of a base never interleave.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from core.application.auth.principal import is_token_scoped_principal
from core.application.knowledge_base.access import Action, workflow_only
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.batches import check_batch
from core.application.knowledge_base.chunking import MAX_PASSAGE
from core.application.knowledge_base.draft_saving import (
    arrived_via,
    save_into_draft,
    store_cards,
)
from core.application.knowledge_base.drafts import (
    known_card_keys,
    published_whole,
    require_open,
    visible_draft,
)
from core.application.knowledge_base.indexing import index_cards
from core.application.knowledge_base.labels import LabelRules, renamed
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
    with_proposed_types,
)
from core.application.knowledge_base.relation_kinds import KindSet, open_kinds
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.schema import TypeSet, publication_problems
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.sync_originals import move_originals, store_sources
from core.application.knowledge_base.sync_records import gone_cards, settle
from core.application.knowledge_base.system_cards import SYSTEM_PREFIX, standard_problems
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext

#: Cards of one publication the audit log names one by one.
MAX_AUDITED_CARDS = 1000
#: Drafts somebody still works on.
_ACTIVE = ("open", "returned", "submitted")
#: What a card of a draft is written with.
_DRAFTED = (
    "card_id",
    "card_key",
    "base_revision",
    "owner_user_id",
    "type_id",
    "fields_jsonb",
    "standard_jsonb",
    "content_jsonb",
    "content_hash",
)


@dataclass(frozen=True, slots=True)
class Publication:
    base_id: str
    snapshot_seq: int
    draft_id: str | None
    #: The cards: ID, revision, and whether each was new, changed, unchanged or, when its
    #: record is gone from the source, unpublished.
    cards: tuple[dict[str, Any], ...]


def card_not_found() -> ServiceNotFoundError:
    message = "Card not found"
    return ServiceNotFoundError(
        message, payload={"error": message, "code": "knowledge_card_not_found"}
    )


def _write_revisions(
    storage: KnowledgeStorage,
    base: Row,
    types: TypeSet,
    seq: int,
    items: Sequence[Mapping[str, Any]],
    *,
    publisher: str,
) -> None:
    """New revisions of cards, each with its ``card``, ``revision``, ``author`` and ``via``."""
    base_id = str(base["id"])
    storage.close_revisions([item["card_id"] for item in items], seq)
    storage.upsert_cards(
        [
            {
                "id": item["card_id"],
                "base_id": base_id,
                "account_id": base["account_id"],
                "card_key": item["card_key"],
                "owner_user_id": item["owner_user_id"],
                "revision": item["revision"],
                "created_by": item["author"],
            }
            for item in items
        ]
    )
    rows = [
        {
            "card_id": item["card_id"],
            "revision": item["revision"],
            "base_id": base_id,
            "content_jsonb": item["card"].content(),
            "type_id": item["card"].type_id or None,
            "fields_jsonb": item["card"].fields,
            "standard_jsonb": item["card"].standard,
            "content_hash": item["card"].content_hash(),
            "published_from": seq,
            "author": item["author"],
            "published_by": publisher,
            "arrived_via": item["via"],
        }
        for item in items
    ]
    storage.insert_revisions(rows)
    storage.set_revision_files(
        [
            (row["card_id"], row["revision"], file_references(row["content_jsonb"]["sources"]))
            for row in rows
        ]
    )
    keys = {item["card_id"]: item["card_key"] for item in items}
    named = [{**row, "card_key": keys[row["card_id"]]} for row in rows]
    index_cards(
        storage,
        base_id,
        str(base["language"]),
        types,
        named,
        passage_chars=base.get("passage_chars", MAX_PASSAGE),
    )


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
    currents = _published_revisions(storage, known)
    labels = LabelRules(base)
    for row in rows:
        path = f"cards[{row['card_key']}]"
        problems = validate_card(card_from_row(row), publishing=True)
        problems += publication_problems(types.get(row["type_id"]), row["fields_jsonb"])
        problems += labels.problems(
            row["type_id"], row["content_jsonb"], currents.get(str(row["card_id"]))
        )
        problems += unconfirmed(row, kinds, types)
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
            now = currents.get(str(row["card_id"]))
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


def _published_revisions(storage: KnowledgeStorage, cards: Mapping[str, Row]) -> dict[str, Row]:
    return storage.revisions_of(
        {
            card_id: int(card["published_revision"])
            for card_id, card in cards.items()
            if card["published_revision"]
        }
    )


def _publish_draft(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    draft_id: str,
    expected_revision: int,
    *,
    older_confirmed: bool = False,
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
    if (
        base["workflow_only"]
        and draft["arrived_via"] != "workflow"
        and not isinstance(scope, RunScope)
    ):
        raise workflow_only()
    require_open(draft, expected_revision)
    rows = storage.draft_cards(draft_id)
    check_batch(storage, draft_id, rows, older_confirmed=older_confirmed)
    gone = gone_cards(storage, draft)
    if not rows and not gone:
        raise validation_failed(
            [FieldError("cards", "required", "The draft has no cards")],
            code="knowledge_card_incomplete",
        )
    if draft["sync_jsonb"]:
        rows = _without_dead_links(storage, base, rows)
    known = storage.cards_by_id(str(base["account_id"]), {str(row["card_id"]) for row in rows})
    proposals = stored_proposals(draft)
    types = with_proposed_types(TypeSet(storage.types(str(base["id"]))), proposals)
    kinds = with_proposed(open_kinds(storage, scope, lock="share"), proposals)
    _check_rows(storage, base, types, kinds, rows, known)
    actor = actor_of(scope)
    seq = storage.next_snapshot(str(base["id"]))
    published = _published_revisions(storage, known)
    result: list[dict[str, Any]] = []
    written: list[dict[str, Any]] = []
    unchanged: list[tuple[Row, Row]] = []
    # A new card is looked after by whoever wrote it, until someone is named.
    owner = storage.user_id(str(draft["author"]))
    for row in rows:
        card = known.get(row["card_id"])
        before = published.get(row["card_id"])
        if before is not None and same_card(before, row):
            if row["owner_user_id"] and row["owner_user_id"] != (card or {})["owner_user_id"]:
                storage.set_owner(row["card_id"], row["owner_user_id"])
            unchanged.append((row, before))
            revision = int(before["revision"])
            result.append({"card_id": row["card_id"], "revision": revision, "change": "unchanged"})
            continue
        revision = int((card or {}).get("last_revision") or 0) + 1
        written.append(
            {
                "card_id": row["card_id"],
                "card_key": row["card_key"],
                "revision": revision,
                "owner_user_id": row["owner_user_id"] or (None if card else owner),
                "card": card_from_row(row),
                "author": str(draft["author"]),
                "via": str(draft["arrived_via"]),
            }
        )
        result.append(
            {
                "card_id": row["card_id"],
                "revision": revision,
                "change": "changed" if before else "new",
            }
        )
    store_sources(
        storage, [(before, row["content_jsonb"].get("sources") or []) for row, before in unchanged]
    )
    move_originals(storage, base, (draft["sync_jsonb"] or {}).get("moved") or {})
    if written:
        _write_revisions(storage, base, types, seq, written, publisher=actor[1])
    # After every card of the draft exists, so that they may link to one another.
    _write_relations(
        storage, base, {row["card_id"]: card_from_row(row) for row in rows}, str(draft["author"])
    )
    result += _unpublish_gone(storage, gone, seq)
    settle(storage, str(base["id"]), draft, {str(row["card_id"]) for row in rows})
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
    storage.delete_batch(draft_id)
    storage.audit(
        account_id=str(scope.account_id),
        command="publish",
        actor=actor,
        target={"base_id": base["id"], "draft_id": draft_id},
        payload={"snapshot_seq": seq, **_audited(result)},
    )
    return Publication(str(base["id"]), seq, draft_id, tuple(result))


def rename_labels(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    kind: str,
    old: str,
    new: str,
    concerns: Callable[[str | None], bool] | None = None,
) -> None:
    """One snapshot for the renamed branch. Keep historical content and draft conflicts.
    ``concerns`` says which types file their cards under the renamed one."""
    base_id = str(base["id"])
    actor = actor_of(scope)[1]
    tree = kind == "category"
    key = "categories" if tree else "tags"

    def relabel(row: Row) -> Card | None:
        if concerns and not concerns(row["type_id"]):
            return None
        labels = row["content_jsonb"].get(key) or []
        changed = tuple(renamed(value, old, new, tree) for value in labels)
        return replace(card_from_row(row), **{key: changed}) if changed != tuple(labels) else None

    items = []
    revisions = {}
    for row in storage.published(base_id):
        if (card := relabel(row)) is None:
            continue
        revisions[row["card_id"]] = row["revision"]
        items.append(
            {
                "card_id": row["card_id"],
                "card_key": row["card_key"],
                "revision": row["revision"] + 1,
                "owner_user_id": None,
                "card": card,
                "author": actor,
                "via": "interface",
            }
        )
    if items:
        seq = storage.next_snapshot(base_id)
        _write_revisions(
            storage, base, TypeSet(storage.types(base_id)), seq, items, publisher=actor
        )
        result = [
            {"card_id": item["card_id"], "revision": item["revision"], "change": "changed"}
            for item in items
        ]
        storage.insert_publication(
            {
                "base_id": base_id,
                "snapshot_seq": seq,
                "kind": "publish",
                "result": {"cards": result},
                "actor": actor,
            }
        )
        storage.audit(
            account_id=str(scope.account_id),
            command="publish",
            actor=actor_of(scope),
            target={"base_id": base_id},
            payload={"snapshot_seq": seq, **_audited(result)},
        )
    for draft in storage.drafts(str(scope.account_id), base_id=base_id, statuses=_ACTIVE):
        # Whoever takes a card out of the draft now is waited for, so that it stays out.
        locked = storage.draft(base_id, draft["id"], lock=True)
        if locked is None or locked["status"] not in _ACTIVE:
            continue
        changed_rows = []
        for row in storage.draft_cards(draft["id"]):
            # Also a card that no longer has the label was made from the revision before.
            behind = row["base_revision"] == revisions.get(row["card_id"])
            card = relabel(row)
            if card is None and not behind:
                continue
            card = card or card_from_row(row)
            updated = {field: row[field] for field in _DRAFTED}
            updated.update(content_jsonb=card.content(), content_hash=card.content_hash())
            if behind:
                updated["base_revision"] += 1
            changed_rows.append(updated)
        if changed_rows:
            storage.upsert_draft_cards(draft["id"], changed_rows)
            storage.update_draft(draft["id"], {"revision": locked["revision"] + 1})


def publish_package(
    storage: KnowledgeStorage, base: Row, rows: Sequence[Row], *, publisher: str
) -> int:
    """Replace what a publisher's base holds with ``rows``, as one publication. Cards that
    are not among them are withdrawn, and cards that did not change keep their revision.
    The caller has locked the base."""
    base_id, account_id = str(base["id"]), str(base["account_id"])
    named = {str(row["card_id"]) for row in rows}
    seq = storage.next_snapshot(base_id)
    result: list[dict[str, Any]] = []
    # First, so that a base may describe another system than before.
    gone = [row for row in storage.published(base_id) if str(row["card_id"]) not in named]
    _withdraw(storage, [str(row["card_id"]) for row in gone], seq)
    result += [
        {"card_id": row["card_id"], "revision": int(row["revision"]), "change": "unpublished"}
        for row in gone
    ]
    known = storage.cards_by_id(account_id, named)
    types = TypeSet(storage.types(base_id))
    current = [
        {**row, "base_revision": (known.get(row["card_id"]) or {}).get("published_revision") or 0}
        for row in rows
    ]
    _check_rows(storage, base, types, KindSet(()), current, known)
    published = _published_revisions(storage, known)
    written = []
    for row in current:
        before = published.get(row["card_id"])
        if before is not None and same_card(before, row):
            revision, change = int(before["revision"]), "unchanged"
        else:
            revision = int((known.get(row["card_id"]) or {}).get("last_revision") or 0) + 1
            change = "changed" if before else "new"
            written.append(
                {
                    "card_id": row["card_id"],
                    "card_key": row["card_key"],
                    "revision": revision,
                    "owner_user_id": None,
                    "card": card_from_row(row),
                    "author": publisher,
                    "via": "publisher",
                }
            )
        result.append({"card_id": row["card_id"], "revision": revision, "change": change})
    if written:
        _write_revisions(storage, base, types, seq, written, publisher=publisher)
    _write_relations(
        storage, base, {row["card_id"]: card_from_row(row) for row in current}, publisher
    )
    if new := [item["card_id"] for item in result if item["change"] == "new"]:
        # Cards of the company may name one of them already, from before it was gone.
        storage.restore_relations(account_id, base_id, new)
    storage.insert_publication(
        {
            "base_id": base_id,
            "snapshot_seq": seq,
            "kind": "publish",
            "result": {"cards": result},
            "actor": publisher,
        }
    )
    return seq


def _without_dead_links(storage: KnowledgeStorage, base: Row, rows: Sequence[Row]) -> list[Row]:
    """Nobody is there to remove a link to a card withdrawn since, so a filling run drops
    it and publishes the rest."""
    drafted = {str(row["card_id"]) for row in rows}
    named = {
        str(link["card_id"]) for row in rows for link in row["content_jsonb"].get("relations") or ()
    }
    targets = storage.cards_by_id(str(base["account_id"]), named - drafted)
    alive = drafted | {key for key, card in targets.items() if card["published_revision"]}
    result = []
    for row in rows:
        links = row["content_jsonb"].get("relations") or []
        kept = [link for link in links if str(link["card_id"]) in alive]
        if len(kept) != len(links):
            row = {**row, "content_jsonb": {**row["content_jsonb"], "relations": kept}}
            row["content_hash"] = card_from_row(row).content_hash()
        result.append(row)
    return result


def _withdraw(storage: KnowledgeStorage, card_ids: Sequence[str], seq: int) -> None:
    if card_ids:
        storage.close_revisions(card_ids, seq)
        storage.unpublish_cards(card_ids)
        storage.delete_passages(card_ids)


def _unpublish_gone(
    storage: KnowledgeStorage, cards: Sequence[Row], seq: int
) -> list[dict[str, Any]]:
    card_ids = [str(card["id"]) for card in cards]
    _withdraw(storage, card_ids, seq)
    storage.mark_sync_gone(card_ids)
    return [
        {"card_id": card_id, "revision": int(card["last_revision"]), "change": "unpublished"}
        for card_id, card in zip(card_ids, cards, strict=True)
    ]


def _audited(cards: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The cards of a publication for the audit log. The journal has those of a large one."""
    if len(cards) <= MAX_AUDITED_CARDS:
        return {"cards": list(cards)}
    return {"card_count": len(cards)}


def _write_relations(
    storage: KnowledgeStorage, base: Row, cards: Mapping[str, Card], author: str
) -> None:
    storage.replace_relations(
        str(base["account_id"]),
        {
            card_id: [(item.kind, item.card) for item in card.relations]
            for card_id, card in cards.items()
        },
        author,
    )


def _take_out(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    draft_id: str,
    expected_revision: int,
    card_ids: Collection[str],
    *,
    older_confirmed: bool,
) -> tuple[str, int]:
    """Move the chosen cards into a draft of their own, so that the others keep waiting in
    theirs. Returns the draft to publish: the same one when nothing would stay behind."""
    draft = visible_draft(storage, scope, str(base["id"]), draft_id, lock=True)
    rows = storage.draft_cards(draft_id)
    chosen = [row for row in rows if str(row["card_id"]) in card_ids]
    if len(chosen) == len(rows):
        return draft_id, expected_revision
    require_open(draft, expected_revision)
    if len(chosen) != len(set(card_ids)):
        raise validation_failed(
            [FieldError("card_ids", "unknown", "Choose cards of this draft")],
            code="knowledge_card_invalid",
        )
    if published_whole(base, draft, rows):
        raise conflict("This draft is published as a whole", "knowledge_draft_whole")
    check_batch(storage, draft_id, chosen, older_confirmed=older_confirmed)
    part = storage.insert_draft(
        {
            "base_id": base["id"],
            "account_id": draft["account_id"],
            "author": draft["author"],
            "arrived_via": draft["arrived_via"],
            "idempotency_key": None,
            "proposals_jsonb": draft["proposals_jsonb"],
        }
    )
    store_cards(storage, part, [{field: row[field] for field in _DRAFTED} for row in chosen])
    storage.delete_draft_cards(draft_id, {str(row["card_id"]) for row in chosen})
    storage.update_draft(draft_id, {"revision": int(draft["revision"]) + 1})
    return part, 1


def publish(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    expected_revision: int,
    *,
    older_confirmed: bool = False,
    card_ids: Collection[str] | None = None,
) -> Publication:
    """Publish exactly the revision that was reviewed. Repeating it changes nothing.
    With ``card_ids`` only these cards of it: the others stay in the draft.
    ``older_confirmed`` says that a person agreed to replace cards that were published after
    the file with the draft's data was made. An assistant cannot say so for them."""
    older_confirmed = older_confirmed and not is_token_scoped_principal(scope)
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.ACCEPT, lock=True)
        if card_ids is not None:
            draft_id, expected_revision = _take_out(
                storage,
                scope,
                base,
                draft_id,
                expected_revision,
                card_ids,
                older_confirmed=older_confirmed,
            )
        return _publish_draft(
            storage, scope, base, draft_id, expected_revision, older_confirmed=older_confirmed
        )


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


def withdraw_card(storage: KnowledgeStorage, scope: ScopeContext, base: Row, card: Row) -> None:
    """Hide a card at once, from open lists and old links too. Its history stays."""
    if card["published_revision"] is None:
        return
    card_id = str(card["id"])
    seq = storage.next_snapshot(str(base["id"]))
    _withdraw(storage, [card_id], seq)
    changed = {"card_id": card_id, "revision": int(card["last_revision"])}
    _journal(storage, scope, base, seq, "unpublish", changed)


def unpublish(
    session: StorageSession, scope: ScopeContext, base_id: str, card_id: str
) -> dict[str, Any]:
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.PUBLISH, lock=True)
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
        if card is None:
            raise card_not_found()
        withdraw_card(storage, scope, base, card)
    return {"card_id": card_id, "revision": int(card["last_revision"]), "status": "unpublished"}


def publish_again(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    card: Row,
    revision: int,
    *,
    via: str = "restore",
) -> int:
    """Publish an earlier revision as a new one, and return its number."""
    base_id, card_id = str(base["id"]), str(card["id"])
    row = storage.revision(card_id, revision)
    if row is None:
        raise card_not_found()
    # Neither can it have a category or a tag that was renamed or deleted since.
    labels = LabelRules(base).available(row["type_id"], row["content_jsonb"])
    content = replace(card_from_row(row), **labels)
    # A card erased or unpublished since then cannot be linked to any more.
    targets = storage.cards_by_id(str(scope.account_id), {item.card for item in content.relations})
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
    item = {
        "card_id": card_id,
        "card_key": str(card["card_key"]),
        "revision": number,
        "owner_user_id": None,
        "card": content,
        "author": str(row["author"]),
        "via": via or str(row["arrived_via"]),
    }
    types = TypeSet(storage.types(base_id))
    _write_revisions(storage, base, types, seq, [item], publisher=actor)
    _write_relations(storage, base, {card_id: content}, actor)
    # Its record is gone from the source, and a person keeps the card all the same.
    storage.keep_gone_card(card_id)
    _journal(storage, scope, base, seq, "restore", {"card_id": card_id, "revision": number})
    return number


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
        number = int(revision or card["last_revision"])
        if card["published_revision"] != number:
            number = publish_again(storage, scope, base, card, number)
    return {"card_id": card_id, "revision": number, "status": "published"}


__all__ = [
    "Publication",
    "card_not_found",
    "publish",
    "publish_again",
    "publish_cards",
    "publish_package",
    "restore",
    "unpublish",
    "withdraw_card",
]
