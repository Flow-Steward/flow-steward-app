"""Save cards into a draft (ADR 0086 §6).

A draft belongs to one base and holds the latest content of the cards it changes. Each
card remembers which published revision it was made from, so that an older draft cannot
undo a newer publication.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, is_manager, open_base
from core.application.knowledge_base.batches import settle_cards
from core.application.knowledge_base.cached_reads import cached_reads
from core.application.knowledge_base.drafts import (
    OPEN_STATUSES,
    can_see_card,
    require_open,
    require_seen_revision,
    visible_draft,
)
from core.application.knowledge_base.file_sources import named_files, readable_files
from core.application.knowledge_base.labels import LabelRules
from core.application.knowledge_base.models import (
    BaseKind,
    Card,
    FieldError,
    Relation,
    card_from_row,
    file_references,
    is_uuid,
    parse_card,
    same_card,
    valid_card_key,
    validate_card,
    validation_failed,
    without_nul,
)
from core.application.knowledge_base.proposals import (
    Proposals,
    proposal_views,
    read_proposals,
    stored_proposals,
    used_proposals,
    with_proposed,
    with_proposed_types,
)
from core.application.knowledge_base.relation_kinds import NewLink, open_kinds, wrong_ends
from core.application.knowledge_base.schema import (
    CardType,
    TypeSet,
    change_values,
    for_type,
    no_such_type,
)
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import (
    SYSTEM_PREFIX,
    change_standard,
    linked_keys,
    named_keys,
)
from core.application.management.scope import ScopeContext

MAX_CARDS_PER_SAVE = 100
#: The parts of a card, beside its links, type and values, which follow the same rule below.
_PARTS = (
    "title",
    "description",
    "sources",
    "categories",
    "tags",
    "review_by",
    "valid_from",
    "valid_to",
    "workflows",
)
#: What empties a part that was sent.
_EMPTY: tuple[Any, ...] = (None, "", [])
MAX_CARDS_PER_DRAFT = 10_000


@dataclass(frozen=True, slots=True)
class DraftRef:
    draft_id: str
    base_id: str
    revision: int
    status: str
    #: The saved cards: ID, key, and whether each is new, changed or unchanged.
    cards: tuple[dict[str, str], ...]
    #: The draft already existed for this idempotency key and was left as it is.
    repeated: bool = False
    #: New kinds of link that an administrator has to confirm before publication.
    proposals: dict[str, Any] = field(default_factory=dict)
    #: Categories and tags of another system that this base does not have, by card.
    unknown_labels: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _hidden_relations(
    storage: KnowledgeStorage, scope: ScopeContext, relations: Sequence[Relation]
) -> list[Relation]:
    """Links to cards the author cannot see. They were not shown, so saving the card
    without them must not remove them."""
    targets = storage.cards_by_id(str(scope.account_id), {item.card for item in relations})
    return [
        item
        for item in relations
        if item.card in targets and not can_see_card(scope, targets[item.card])
    ]


def _stored_relations(row: Row | None) -> list[Relation]:
    content = (row or {}).get("content_jsonb") or {}
    return [Relation(item["kind"], item["card_id"]) for item in content.get("relations") or ()]


def _with_stored(raw: Mapping[str, Any], card: Card, before: Row) -> Card:
    """The one rule for every correction of a card, whoever sends it: a part that is not
    sent stays as it is, and one that is sent empty is emptied."""
    if not before:
        return card
    stored = card_from_row(before)
    return replace(card, **{part: getattr(stored, part) for part in _PARTS if part not in raw})


def _new_id() -> str:
    return str(uuid.uuid4())


class Save:
    """One save into one draft: resolves identities first, then links between them."""

    def __init__(
        self,
        storage: KnowledgeStorage,
        scope: ScopeContext,
        base: Row,
        rows: list[Row],
        via: str,
        stored: Proposals,
        proposed: Mapping[str, Any] | None,
        promised: Sequence[Mapping[str, Any]] = (),
        leave_unknown_labels: bool = False,
    ):
        self.storage = cached_reads(storage)
        self.scope, self.base, self.via = scope, base, via
        self.rows = {str(row["card_id"]): row for row in rows}
        self.rows_by_key = {str(row["card_key"]): row for row in rows}
        #: Every card of the draft and of this save by key, for the links between them;
        #: ``promised`` are lines of a file that will be sent again under the same ID.
        self.ids = {str(row["card_key"]): str(row["card_id"]) for row in (*promised, *rows)}
        self.drafted = set(self.ids.values())
        self.promised = {str(row["card_id"]): row["type_id"] for row in promised}
        self.types = TypeSet(storage.types(str(base["id"])))
        # No kind can be deleted before this save has ended.
        self.kinds = open_kinds(storage, scope, lock="share")
        self.proposals, self.errors = read_proposals(self.kinds, self.types, proposed, stored)
        with_proposed(self.kinds, self.proposals)
        with_proposed_types(self.types, self.proposals)
        self.new_links: list[NewLink] = []
        self.labels = LabelRules(base)
        self.leave_unknown_labels = leave_unknown_labels
        self.unknown_labels: dict[str, tuple[str, ...]] = {}

    def _identity(self, raw: Mapping[str, Any], path: str) -> dict[str, Any] | None:
        card_id = str(raw.get("card_id") or "").strip()
        key = str(raw.get("card_key") or "").strip()
        row: Row | None = None
        published: Row | None = None
        if card_id:
            row = self.rows.get(card_id)
            if is_uuid(card_id):
                found = self.storage.cards_by_id(str(self.scope.account_id), {card_id})
                published = found.get(card_id)
                if published and str(published["base_id"]) != str(self.base["id"]):
                    published = None
            if row is None and published is None:
                self.errors.append(
                    FieldError(f"{path}.card_id", "not_found", "This base has no such card")
                )
                return None
        elif key:
            row = self.rows_by_key.get(key)
            published = self.storage.cards_by_key(self.base["id"], {key}).get(key)
        if key and not valid_card_key(key):
            self.errors.append(
                FieldError(f"{path}.card_key", "invalid", "A short key without spaces is expected")
            )
            return None
        known = row["card_key"] if row else published["card_key"] if published else None
        if key and known and key != known:
            self.errors.append(
                FieldError(f"{path}.card_key", "invalid", f"The key of this card is '{known}'")
            )
            return None
        if row:
            identity = str(row["card_id"])
        else:
            identity = str(published["id"]) if published else self.ids.get(key) or _new_id()
        current = int((published or {}).get("published_revision") or 0)
        return {
            "card_id": identity,
            "card_key": known or key or f"card-{uuid.uuid4().hex[:12]}",
            "row": row,
            "published": published if current else None,
            "current_revision": current,
        }

    def _base_revision(self, raw: Mapping[str, Any], known: Mapping[str, Any], path: str) -> int:
        """The revision this content was made from. A person who reviewed a conflict names
        the revision they looked at; otherwise the first save decides."""
        current = int(known["current_revision"])
        named = raw.get("base_revision")
        if named is None and known["row"]:
            return int(known["row"]["base_revision"])
        if named is None:
            if current and self.via == "mcp":
                # An assistant may have read the card long ago. Guessing the newest
                # revision would undo what was published since, without a conflict.
                self.errors.append(
                    FieldError(
                        f"{path}.base_revision",
                        "required",
                        "Name the revision of the published card this text was made from",
                    )
                )
            return current
        if not isinstance(named, int) or isinstance(named, bool) or not 0 <= named <= current:
            self.errors.append(
                FieldError(f"{path}.base_revision", "invalid", "This card has no such revision")
            )
            return current
        return named

    def _stored_links(self, known: Mapping[str, Any]) -> list[Relation]:
        """The links the card has, without those to cards that were deleted since."""
        links = self._previous(known)
        there = self.storage.cards_by_id(str(self.scope.account_id), {item.card for item in links})
        return [item for item in links if item.card in there or item.card in self.drafted]

    def _link(self, card: Card, known: Mapping[str, Any], path: str) -> list[Relation]:
        links: dict[Relation, None] = {}
        before = set(self._previous(known))
        ids = {item.card for item in card.relations if is_uuid(item.card)}
        existing = self.storage.cards_by_id(str(self.scope.account_id), ids)
        keys = {item.card for item in card.relations} - ids
        named = self.storage.cards_by_key(self.base["id"], keys)
        existing = {key: row for key, row in existing.items() if can_see_card(self.scope, row)}
        named = {key: row for key, row in named.items() if can_see_card(self.scope, row)}
        for index, item in enumerate(card.relations):
            target: str | None = None
            if item.card in self.drafted or item.card in existing:
                target = item.card
            elif item.card in self.ids:
                target = self.ids[item.card]
            elif item.card in named:
                target = str(named[item.card]["id"])
            where = f"{path}.relations[{index}].card_id"
            if target is None:
                self.errors.append(FieldError(where, "not_found", "There is no such card"))
            elif target == known["card_id"]:
                self.errors.append(FieldError(where, "invalid", "A card cannot link to itself"))
            else:
                link = self._of_kind(item, target, before, known, f"{path}.relations[{index}]")
                links.setdefault(link)
        for item in _hidden_relations(self.storage, self.scope, list(before)):
            links.setdefault(item)
        return list(links)

    def _of_kind(
        self,
        item: Relation,
        target: str,
        before: set[Relation],
        known: Mapping[str, Any],
        path: str,
    ) -> Relation:
        """The link with the ID of its kind. A link the card already had stays, also when
        its kind was hidden or connects other types by now."""
        if Relation(item.kind, target) in before:
            return Relation(item.kind, target)
        kind = self.kinds.find(item.kind)
        if kind is None:
            message = (
                f"There is no kind of link “{item.kind}”. Kinds: {self.kinds.names()}. "
                "When none fits, propose a new one in proposals.relation_kinds"
            )
            self.errors.append(FieldError(f"{path}.kind", "not_found", message))
            return item
        link = Relation(kind.id, target)
        if link not in before:
            if kind.hidden:
                message = f"“{kind.name}” is hidden, so new links cannot have it"
                self.errors.append(FieldError(f"{path}.kind", "hidden", message))
            self.new_links.append(NewLink(known["card_id"], target, kind, path))
        return link

    def _check_ends(self, saved: Sequence[Mapping[str, Any]]) -> None:
        drafted = {**self.promised, **{key: row["type_id"] for key, row in self.rows.items()}}
        drafted |= {row["card_id"]: row["type_id"] for row in saved}
        self.errors += wrong_ends(self.storage, self.scope, self.kinds, self.new_links, drafted)

    def _type(self, raw: Mapping[str, Any], before: Row, path: str) -> CardType | None:
        """The card's type by name or ID. Not sent, it stays: its values depend on it."""
        if "entity_type" not in raw:
            return self.types.get(before.get("type_id"))
        name = str(raw["entity_type"] or "").strip()
        if not name:
            return None
        found = self.types.find(name)
        if not found:
            message = no_such_type(self.types)
            self.errors.append(FieldError(f"{path}.entity_type", "not_found", message))
        return found[0] if found else None

    @staticmethod
    def _label(card_type: CardType | None, before: Row) -> str:
        if card_type is None:
            return ""
        if before.get("type_id") == card_type.id:
            return str(before["content_jsonb"].get("entity_type") or "")
        return card_type.name

    def _workflows(self, card: Card, before: Row, path: str) -> tuple[str, ...]:
        """A link to a workflow deleted since stays, so that the card still says it."""
        kept = set((before.get("content_jsonb") or {}).get("workflows") or ())
        known = self.storage.workflows(str(self.scope.account_id), set(card.workflows) - kept)
        for index, item in enumerate(card.workflows):
            if item not in kept and item not in known:
                where = f"{path}.workflows[{index}]"
                self.errors.append(FieldError(where, "not_found", "There is no such workflow"))
        return card.workflows

    def _sources(self, card: Card, before: Row, path: str) -> tuple[dict[str, Any], ...]:
        old = (before.get("content_jsonb") or {}).get("sources") or ()
        sources, errors = named_files(
            self.storage, self.scope, str(self.base["id"]), card.sources, old, path
        )
        self.errors += errors
        return sources

    def _standard(
        self, raw: Mapping[str, Any], known: Mapping[str, Any], before: Row, path: str
    ) -> dict[str, Any]:
        """The fields the standard of system descriptions fixes. Not sent, they stay."""
        stored: dict[str, Any] = before.get("standard_jsonb") or {}
        if raw.get("standard", stored) in _EMPTY:
            return {}
        if not raw.get("standard"):
            return stored
        key = str(known["card_key"])
        standard, errors = change_standard(stored, raw["standard"], key)
        if self.base["kind"] != BaseKind.SYSTEM:
            message = "Only a base with the description of a system has such cards"
            errors = [FieldError("standard", "invalid", message)]
        elif standard.get("manifest"):
            errors += self._other_system(key, standard["manifest"])
        self.errors += [error.under(path) for error in errors]
        return standard

    def _other_system(self, key: str, manifest: Mapping[str, Any]) -> list[FieldError]:
        """A base describes one system in one environment."""
        current = self.storage.system_card(str(self.base["id"]))
        named = {item for item in self.ids if item.startswith(SYSTEM_PREFIX)}
        named |= {str(current["card_key"])} if current else set()
        if others := sorted(named - {key}):
            message = f"This base describes {others[0]}. Make another base for {key}"
            return [FieldError("card_key", "second_system", message)]
        described = (current or {}).get("standard_jsonb", {}).get("manifest", {})
        before, now = described.get("environment"), manifest.get("environment")
        if before and now and before != now:
            message = f"This base describes the environment “{before}”. Make another for “{now}”"
            return [FieldError("standard.manifest.environment", "second_system", message)]
        return []

    def _described_links(self, standard: Mapping[str, Any]) -> list[Relation]:
        """Links to the cards the values name. One that does not exist yet has no link; it
        is asked for when the card is published."""
        named = linked_keys(standard)
        if not named:
            return []
        existing = self.storage.cards_by_key(self.base["id"], {key for _kind, key in named})
        links = []
        for kind, key in named:
            if key in self.ids:
                links.append(Relation(kind, self.ids[key]))
            elif key in existing and can_see_card(self.scope, existing[key]):
                links.append(Relation(kind, str(existing[key]["id"])))
        return links

    def _relations(
        self,
        raw: Mapping[str, Any],
        card: Card,
        known: Mapping[str, Any],
        before: Row,
        standard: Mapping[str, Any],
        path: str,
    ) -> tuple[Relation, ...]:
        """The author's links and those of the described values, which follow the values."""
        links = self._link(card, known, path) if "relations" in raw else self._stored_links(known)
        gone = set(self._described_links(before.get("standard_jsonb") or {}))
        named = [item for item in self._described_links(standard) if item.card != known["card_id"]]
        kept = [item for item in links if item not in gone]
        return tuple(dict.fromkeys([*kept, *named]))

    def _previous(self, known: Mapping[str, Any]) -> list[Relation]:
        if known["row"]:
            return _stored_relations(known["row"])
        if known["published"]:
            return _stored_relations(
                self.storage.revision(known["card_id"], known["current_revision"])
            )
        return []

    def _warm(self, cards: Sequence[Mapping[str, Any]], parsed: Sequence[Card]) -> None:
        """Read what the cards name at once, and not card by card."""
        account_id, base_id = str(self.scope.account_id), str(self.base["id"])
        ids = {str(raw.get("card_id") or "").strip() for raw in cards}
        named = {item.card for card in parsed for item in card.relations}
        keys = {str(raw.get("card_key") or "").strip() for raw in cards} | named
        by_key = self.storage.cards_by_key(base_id, {key for key in keys if key})
        found = {str(row["id"]): row for row in by_key.values()}
        found |= self.storage.cards_by_id(account_id, {i for i in ids | named if is_uuid(i)})
        current = self.storage.revisions_of(
            {
                card_id: int(row["published_revision"])
                for card_id, row in found.items()
                if row["published_revision"] and str(row["base_id"]) == base_id
            }
        )
        before = [*self.rows.values(), *current.values()]
        self.storage.cards_by_id(
            account_id, {link.card for row in before for link in _stored_relations(row)}
        )
        self.storage.workflows(account_id, {item for card in parsed for item in card.workflows})
        self.storage.cards_by_key(base_id, named_keys(before))
        sources = [source for card in parsed for source in card.sources]
        sources += [
            source for row in before for source in row["content_jsonb"].get("sources") or ()
        ]
        files = {str(source["file_id"]) for source in sources if source.get("file_id")}
        seen = readable_files(self.storage, self.scope, sorted(files))
        if seen:
            self.storage.lock_files(seen)
            self.storage.file_versions(base_id, seen)

    def check(self, cards: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
        """The rows of the cards by index. What is wrong with them is in ``errors``, by path."""
        read = [parse_card(raw) for raw in cards]
        cards = [without_nul(raw) for raw in cards]
        self._warm(cards, [card for card, _errors in read])
        prepared: dict[int, tuple[Mapping[str, Any], Card, dict[str, Any], str]] = {}
        sent: set[str] = set()
        for index, (raw, (card, errors)) in enumerate(zip(cards, read, strict=True)):
            path = f"cards[{index}]"
            self.errors += [error.under(path) for error in errors]
            known = self._identity(raw, path)
            if known is None:
                continue
            if known["card_key"] in sent:
                self.errors.append(FieldError(path, "duplicate", "The card is sent twice"))
                continue
            sent.add(known["card_key"])
            self._owner(raw, path)
            prepared[index] = (raw, card, known, path)
            # Later cards of the same save may link to this one, and earlier ones too.
            self.ids.setdefault(known["card_key"], known["card_id"])
            self.drafted.add(known["card_id"])
        saved = {index: self._row(*item) for index, item in prepared.items()}
        self._check_ends(list(saved.values()))
        return saved

    def _owner(self, raw: Mapping[str, Any], path: str) -> None:
        owner = str(raw.get("owner_user_id") or "").strip()
        people = self.storage.account_users(str(self.scope.account_id)) if owner else []
        if owner and owner not in {person["id"] for person in people}:
            message = "The owner is not a user of this account"
            self.errors.append(FieldError(f"{path}.owner_user_id", "not_found", message))

    def run(self, cards: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        saved = self.check(cards)
        if self.errors:
            raise validation_failed(self.errors, code="knowledge_card_invalid")
        return list(saved.values())

    def _row(
        self, raw: Mapping[str, Any], card: Card, known: Mapping[str, Any], path: str
    ) -> dict[str, Any]:
        row, published = known["row"], known["published"]
        current = (
            self.storage.revision(known["card_id"], known["current_revision"])
            if published
            else None
        )
        before = row or current or {}
        card = _with_stored(raw, card, before)
        self.errors += [error.under(path) for error in validate_card(card, publishing=False)]
        card_type = self._type(raw, before, path)
        fields = for_type(
            before.get("fields_jsonb"), before.get("type_id"), card_type.id if card_type else None
        )
        sent = raw.get("fields", {})
        if sent in _EMPTY:
            sent = {item.key: None for item in card_type.fields} if card_type else {}
        if sent:
            fields, errors = change_values(card_type, fields, sent)
            self.errors += [error.under(path) for error in errors]
        standard = self._standard(raw, known, before, path)
        card = replace(
            card,
            relations=self._relations(raw, card, known, before, standard, path),
            workflows=self._workflows(card, before, path),
            sources=self._sources(card, before, path),
            type_id=card_type.id if card_type else "",
            # Not renamed with the type, or every card would count as changed.
            entity_type=self._label(card_type, before),
            fields=fields,
            standard=standard,
        )
        if self.leave_unknown_labels:
            labels, unknown = self.labels.chosen(card.type_id, card.content(), before)
            if unknown:
                self.unknown_labels[known["card_id"]] = unknown
        else:
            labels = self.labels.spelled(card.type_id, card.content())
        card = replace(card, **labels)
        self.errors += [
            error.under(path)
            for error in self.labels.problems(card.type_id, card.content(), current)
        ]
        content_hash = card.content_hash()
        stored = {"content_hash": content_hash, "type_id": card.type_id or None}
        change = "new"
        if current:
            change = "unchanged" if same_card(current, stored) else "changed"
        return {
            "card_id": known["card_id"],
            "card_key": known["card_key"],
            "base_revision": self._base_revision(raw, known, path),
            "owner_user_id": str(raw.get("owner_user_id") or "").strip()
            or (row or {}).get("owner_user_id"),
            "content_jsonb": card.content(),
            "fields_jsonb": card.fields,
            "standard_jsonb": card.standard,
            **stored,
            "change": change,
        }


def prepare_cards(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    cards: Sequence[Mapping[str, Any]],
    *,
    rows: list[Row] | None = None,
    via: str,
) -> list[dict[str, Any]]:
    """The cards as they would be stored beside the ``rows`` of a draft, each with whether
    it is new, changed or unchanged. Nothing is written."""
    return Save(storage, scope, base, rows or [], via, stored_proposals(None), None).run(cards)


def store_cards(storage: KnowledgeStorage, draft_id: str, saved: Sequence[Row]) -> None:
    if not saved:
        return
    storage.upsert_draft_cards(draft_id, saved)
    storage.set_files_of_draft(
        draft_id,
        {str(row["card_id"]): file_references(row["content_jsonb"]["sources"]) for row in saved},
    )


def _drafted(saved: Sequence[Row]) -> tuple[dict[str, str], ...]:
    return tuple({key: row[key] for key in ("card_id", "card_key", "change")} for row in saved)


def create_draft(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    saved: Sequence[Row],
    *,
    via: str,
    idempotency_key: str | None = None,
    proposals: Proposals | None = None,
    waiting: Sequence[Row] = (),
) -> DraftRef:
    """A new draft with cards that were prepared, and what it proposes to add. ``waiting``
    are lines of a file with errors, which use what is proposed too."""
    base_id = str(base["id"])
    draft_id = storage.insert_draft(
        {
            "base_id": base_id,
            "account_id": str(scope.account_id),
            "author": actor_of(scope)[1],
            "arrived_via": via,
            "idempotency_key": idempotency_key,
            "proposals_jsonb": used_proposals(
                proposals or stored_proposals(None), [*saved, *waiting]
            ),
        }
    )
    store_cards(storage, draft_id, saved)
    views = proposal_views(proposals or stored_proposals(None), saved)
    return DraftRef(draft_id, base_id, 1, "open", _drafted(saved), proposals=views)


def drafted_changes(storage: KnowledgeStorage, rows: Sequence[Row]) -> tuple[dict[str, str], ...]:
    """What the cards of a saved draft change, against the versions they were made from."""
    before = storage.revisions_of(
        {str(row["card_id"]): int(row["base_revision"]) for row in rows if row["base_revision"]}
    )

    def change(row: Row) -> str:
        current = before.get(str(row["card_id"]))
        if current is None:
            return "changed" if row["base_revision"] else "new"
        return "unchanged" if same_card(current, row) else "changed"

    return _drafted([{**row, "change": change(row)} for row in rows])


def touch_draft(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    draft: Row,
    via: str,
    proposals: Proposals,
    whole: Sequence[Row],
) -> tuple[int, str]:
    """The next revision of a draft whose cards change, and its status."""
    revision = int(draft["revision"]) + 1
    # What an operator changes after sending has to be sent again.
    status = draft["status"] if is_manager(scope) else "open"
    # Once an assistant has written in it, a person has to look at it as such. An imported
    # description also stays one while a person corrects it.
    arrived = (via, draft["arrived_via"])
    storage.update_draft(
        str(draft["id"]),
        {
            "revision": revision,
            "status": status,
            "arrived_via": next((item for item in ("mcp", "import") if item in arrived), via),
            "proposals_jsonb": used_proposals(proposals, whole),
        },
    )
    return revision, status


def save_into_draft(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    cards: Sequence[Mapping[str, Any]],
    *,
    draft_id: str | None,
    expected_revision: int | None,
    via: str,
    idempotency_key: str | None = None,
    proposals: Mapping[str, Any] | None = None,
    most: int = MAX_CARDS_PER_SAVE,
    leave_unknown_labels: bool = False,
) -> DraftRef:
    """Add or replace the named cards; the caller has checked access to the base. With
    ``leave_unknown_labels`` a category the base does not have is left out and reported
    instead of refusing the save: nobody is there to choose another one."""
    if not 1 <= len(cards) <= most:
        raise validation_failed(
            [FieldError("cards", "invalid", f"1 to {most} cards are expected")],
            code="knowledge_card_invalid",
        )
    author = actor_of(scope)[1]
    base_id = str(base["id"])
    if draft_id is None and idempotency_key:
        known = storage.draft_by_key(base_id, author, idempotency_key)
        if known is not None and known["status"] in OPEN_STATUSES and known["revision"] == 1:
            cards_made = storage.draft_cards(known["id"])
            made = drafted_changes(storage, cards_made)
            waiting = proposal_views(stored_proposals(known), cards_made)
            return DraftRef(known["id"], base_id, 1, known["status"], made, True, waiting)
        if known is not None:
            # Finished or changed since: this is a new request that looks the same.
            storage.update_draft(known["id"], {"idempotency_key": None})
    draft: Row | None = None
    rows: list[Row] = []
    if draft_id is not None:
        require_seen_revision(expected_revision)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        rows = storage.draft_cards(draft_id)
    save = Save(
        storage,
        scope,
        base,
        rows,
        via,
        stored_proposals(draft),
        proposals,
        leave_unknown_labels=leave_unknown_labels,
    )
    saved = save.run(cards)
    whole = list({row["card_id"]: row for row in [*rows, *saved]}.values())
    if len(whole) > MAX_CARDS_PER_DRAFT:
        raise validation_failed(
            [FieldError("cards", "too_many", f"At most {MAX_CARDS_PER_DRAFT} cards in a draft")],
            code="knowledge_card_invalid",
        )
    if draft is None:
        made = create_draft(
            storage,
            scope,
            base,
            saved,
            via=via,
            idempotency_key=idempotency_key,
            proposals=save.proposals,
        )
        return replace(made, unknown_labels=save.unknown_labels)
    revision, status = touch_draft(storage, scope, draft, via, save.proposals, whole)
    store_cards(storage, str(draft_id), saved)
    settle_cards(storage, str(draft_id), saved)
    views = proposal_views(save.proposals, whole)
    return DraftRef(
        str(draft_id),
        base_id,
        revision,
        status,
        _drafted(saved),
        proposals=views,
        unknown_labels=save.unknown_labels,
    )


def arrived_via(scope: ScopeContext) -> str:
    return {"token": "mcp", "workflow": "workflow"}.get(actor_of(scope)[0], "interface")


def save_draft(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    cards: Sequence[Mapping[str, Any]],
    *,
    draft_id: str | None = None,
    expected_revision: int | None = None,
    via: str | None = None,
    idempotency_key: str | None = None,
    proposals: Mapping[str, Any] | None = None,
    most: int = MAX_CARDS_PER_SAVE,
) -> DraftRef:
    """A draft saved with a token came from an assistant, and the interface says so."""
    with session() as storage:
        # Locked, so that a card erased meanwhile cannot come back inside this draft.
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=True)
        return save_into_draft(
            storage,
            scope,
            base,
            cards,
            draft_id=draft_id,
            expected_revision=expected_revision,
            via=via or arrived_via(scope),
            idempotency_key=idempotency_key,
            proposals=proposals,
            most=most,
        )


__all__ = [
    "MAX_CARDS_PER_DRAFT",
    "MAX_CARDS_PER_SAVE",
    "DraftRef",
    "Save",
    "arrived_via",
    "create_draft",
    "drafted_changes",
    "prepare_cards",
    "save_draft",
    "save_into_draft",
    "store_cards",
    "touch_draft",
]
