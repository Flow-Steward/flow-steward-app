"""Cards made from the records of another system: a database, a price list, a folder
(ADR 0086 §12).

A workflow compares what the system has now with what its cards were made from, writes only
the difference into one draft, and publishes it. A set is the records one workflow reads
from one place. It never unpublishes a card that it did not create.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping, Sequence
from typing import Any, NoReturn

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.draft_saving import (
    MAX_CARDS_PER_DRAFT,
    create_draft,
    save_into_draft,
)
from core.application.knowledge_base.drafts import can_see_card
from core.application.knowledge_base.models import (
    FieldError,
    file_references,
    same_card,
    valid_card_key,
    validation_failed,
)
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.sync_records import remember

MAX_RECORD_KEY = 500
#: More missing records than this, in percent of the set, look like a broken source. The
#: draft then waits for an administrator.
MAX_GONE_PERCENT = 20
VIA = "workflow"


def _refuse(
    path: str, code: str, message: str, *, reason: str = "knowledge_step_invalid"
) -> NoReturn:
    raise validation_failed([FieldError(path, code, message)], code=reason)


def source_hash(record: Mapping[str, Any], columns: Sequence[str] = ()) -> str:
    """Whether a record changed in its system, by the whole row or by the named columns."""
    values = {name: record.get(name) for name in columns} if columns else dict(record)
    text = json.dumps(values, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _parts(card: Mapping[str, Any]) -> list[str]:
    """The names of what a model wrote: a text, or one value of a described card."""
    parts = [name for name in ("title", "description", "categories", "tags") if name in card]
    parts += [f"fields.{key}" for key in card.get("fields") or {}]
    described = card.get("standard")
    values = described.get("fields") if isinstance(described, Mapping) else None
    return parts + [f"standard.{key}" for key in values or {}]


def _part_hash(row: Row, part: str) -> str:
    """What the draft says there now."""
    group, _, key = part.partition(".")
    if group == "standard":
        value = ((row.get("standard_jsonb") or {}).get("fields") or {}).get(key)
    elif key:
        value = (row.get("fields_jsonb") or {}).get(key)
    else:
        value = row["content_jsonb"].get(part)
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _without(card: Mapping[str, Any], parts: Collection[str]) -> dict[str, Any]:
    """The card without these parts, so that they stay as they are in the draft."""
    left = {name: value for name, value in card.items() if name not in parts}
    for name in ("fields", "standard"):
        inside = left.get(name)
        if not isinstance(inside, Mapping):
            continue
        values = inside if name == "fields" else inside.get("fields") or {}
        values = {key: value for key, value in values.items() if f"{name}.{key}" not in parts}
        left[name] = values if name == "fields" else {**inside, "fields": values}
    return left


def _keyed(
    records: Sequence[Any], key_column: str, columns: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """The records by key, each with its hash and its place in the list."""
    found: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(records):
        path = f"records[{index}]"
        if not isinstance(record, Mapping):
            _refuse(path, "invalid", "A record is a row with named columns")
        key = str(record.get(key_column) if record.get(key_column) is not None else "").strip()
        if not key or len(key) > MAX_RECORD_KEY:
            _refuse(path, "key_missing", f"This record has no usable value in “{key_column}”")
        if key in found:
            _refuse(path, "key_repeated", f"“{key}” is in the source twice, so it names no record")
        if missing := [name for name in columns if name not in record]:
            _refuse(path, "column_missing", f"This record has no column “{missing[0]}”")
        found[key] = {"index": index, "record": dict(record), "hash": source_hash(record, columns)}
    return found


def _waiting(drafts: Sequence[Row], sync_set: str) -> dict[str, dict[str, Any]]:
    """The records that already wait in a draft, by key, with the card each one has there."""
    waiting: dict[str, dict[str, Any]] = {}
    for draft in drafts:
        sync = draft["sync_jsonb"]
        if sync.get("set") == sync_set:
            for card_id, record in (sync.get("records") or {}).items():
                waiting[record["key"]] = {"hash": record["hash"], "card_id": card_id}
        for record in sync.get("completes") or ():
            if record["set"] == sync_set:
                waiting[record["key"]] = {"hash": record["hash"], "card_id": None}
    return waiting


def _state(known: Row | None, waits: Mapping[str, Any] | None, now: str) -> str:
    if waits:
        return "waiting" if waits["hash"] == now else "changed"
    if known is None:
        return "new"
    if known["card_id"] and known["published_revision"] is None and not known["gone_at"]:
        # A person withdrew this card. The source does not bring it back.
        return "withdrawn"
    if known["source_hash"] != now:
        return "changed"
    return "returned" if known["gone_at"] and not known["published_revision"] else "unchanged"


def compare(
    session: StorageSession, scope: RunScope, base_id: str, request: Mapping[str, Any]
) -> dict[str, Any]:
    """What is new, changed or gone in the source. The answer holds the records that were
    sent, IDs and counts, and nothing of a card."""
    sync_set = str(request.get("sync_set") or "").strip()
    if not 1 <= len(sync_set) <= MAX_RECORD_KEY:
        _refuse("sync_set", "required", "Name what the records are, such as “hotels”")
    records = request.get("records")
    if not isinstance(records, list):
        _refuse("records", "invalid", "The records are not a list of rows")
    full = request.get("full_list") is True
    # Whoever reads a long source in parts says so with ``seen``. Any other part of a list
    # would leave the rest out, in every run and unnoticed.
    in_parts = request.get("incomplete") == "more" and not full and "seen" in request
    if request.get("incomplete") and not in_parts:
        _refuse(
            "records",
            "incomplete",
            "The source gave only a part of its records, so some would be left out unnoticed. "
            "Read it to the end in parts, each with the “seen” of the one before",
            reason="knowledge_source_incomplete",
        )
    by_key = _keyed(
        records, str(request.get("record_key") or ""), list(request.get("compare_by") or ())
    )
    unfinished: list[str] = []
    if request.get("earlier") is not None:
        if not isinstance(request["earlier"], list):
            _refuse("earlier", "invalid", "The earlier records are not a list of rows")
        before = {
            str(row.get(str(request.get("record_key")))).strip(): source_hash(
                row, list(request.get("compare_by") or ())
            )
            for row in request["earlier"]
            if isinstance(row, Mapping)
        }
        unfinished = [key for key, item in by_key.items() if before.get(key) != item["hash"]]
    seen = sorted({*map(str, request.get("seen") or ()), *by_key})
    if full and not seen:
        _refuse(
            "records",
            "empty",
            "The source has no records at all. That is more likely an error than an empty list, "
            "so no card is unpublished",
            reason="knowledge_source_empty",
        )
    workflow = scope.run.workflow_id
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        rows = storage.sync_records(base_id, workflow, sync_set, None if full else list(by_key))
        waiting = _waiting(storage.sync_drafts(base_id, workflow), sync_set)
    known = {str(row["record_key"]): row for row in rows}
    counts = dict.fromkeys(
        ("new", "changed", "unchanged", "gone", "returned", "waiting", "withdrawn", "unfinished"),
        0,
    )
    to_write, returned = [], []
    for key, item in by_key.items():
        if key in unfinished:
            counts["unfinished"] += 1
            continue
        state = _state(known.get(key), waiting.get(key), item["hash"])
        counts[state] += 1
        if state in {"new", "changed"}:
            to_write.append({"key": key, "sync_set": sync_set, "change": state, **item})
        elif state == "returned":
            returned.append(key)
    gone: set[str] = set()
    if full:
        published = {
            key for key, row in known.items() if row["owned"] and row["published_revision"]
        }
        gone = (published | {key for key, row in waiting.items() if row["card_id"]}) - set(seen)
        counts["gone"] = len(gone)
    return {
        "base_id": base_id,
        "sync_set": sync_set,
        "workflow_id": workflow,
        "full_list": full,
        "counts": counts,
        # How many records a step with a model would have to describe.
        "to_write": to_write,
        "returned": returned,
        "gone": sorted(gone),
        # Given to the next Compare when a long source is read in parts.
        "seen": seen,
        # Changed between two readings. The next run looks at them again.
        "unfinished": unfinished,
    }


class _Changes:
    """One comparison written into the one draft its set has."""

    def __init__(
        self,
        storage: KnowledgeStorage,
        scope: RunScope,
        base: Row,
        comparison: Mapping[str, Any],
    ):
        self.storage, self.scope, self.base = storage, scope, base
        self.base_id = str(base["id"])
        self.workflow = scope.run.workflow_id
        self.set = str(comparison.get("sync_set") or "")
        if (comparison.get("base_id"), comparison.get("workflow_id")) != (
            self.base_id,
            self.workflow,
        ):
            _refuse(
                "comparison", "invalid", "This is not the result of Compare for the same base here"
            )
        self.comparison = comparison
        self.known = {
            str(row["record_key"]): row
            for row in storage.sync_records(self.base_id, self.workflow, self.set)
        }
        drafts = storage.sync_drafts(self.base_id, self.workflow)
        self.draft = next((row for row in drafts if row["sync_jsonb"].get("set") == self.set), None)
        sync = (self.draft or {}).get("sync_jsonb") or {}
        self.records: dict[str, dict[str, Any]] = dict(sync.get("records") or {})
        self.gone: dict[str, str] = dict(sync.get("gone") or {})
        self.completes: list[dict[str, Any]] = list(sync.get("completes") or ())
        self.rows = {
            str(row["card_id"]): row
            for row in (storage.draft_cards(self.draft["id"]) if self.draft else ())
        }

    def _edited(self, items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """Leave what a person corrected in the waiting draft. Only a text a model wrote is
        left: a value of the source is right by definition."""
        drafted = {record["key"]: card_id for card_id, record in self.records.items()}
        kept = []
        for item in items:
            card_id = drafted.get(item["key"], "")
            row = self.rows.get(card_id)
            written = dict(self.records.get(card_id, {}).get("written") or {}) if row else {}
            edited = {part: was for part, was in written.items() if _part_hash(row, part) != was}
            item["written"], item["edited"] = written, edited
            if edited:
                item["card"] = _without(item["card"], edited)
                kept.append({"card_key": row["card_key"], "parts": sorted(edited)})
        return kept

    def _remember_texts(self, items: Sequence[dict[str, Any]], draft_id: str) -> None:
        """What a model wrote, to see later whether a person changed it. A correction stays
        one: its part keeps the mark of what the model had written."""
        if not any(item.get("authored") or item["written"] for item in items):
            return
        rows = {str(row["card_id"]): row for row in self.storage.draft_cards(draft_id)}
        by_key = {record["key"]: (card, record) for card, record in self.records.items()}
        for item in items:
            card_id, record = by_key[item["key"]]
            now = {
                part: _part_hash(rows[card_id], part) for part in _parts(item.get("authored") or {})
            }
            record["written"] = {**item["written"], **now, **item["edited"]}

    def _drop_gone(self) -> None:
        """Take out what the source has no more, and what it has again."""
        seen = set(self.comparison.get("seen") or ())
        missing = set(self.comparison.get("gone") or ())
        doomed = {card for card, record in self.records.items() if record["key"] in missing}
        if doomed and self.draft:
            self.storage.delete_draft_cards(self.draft["id"], doomed)
        for card_id in doomed:
            self.rows.pop(card_id, None)
            del self.records[card_id]
        if self.comparison.get("full_list"):
            self.gone = {}
        self.gone = {card: key for card, key in self.gone.items() if key not in seen}
        for key in sorted(missing):
            row = self.known.get(key)
            if row and row["owned"] and row["card_id"] and row["published_revision"]:
                self.gone[str(row["card_id"])] = key

    def _raw(self, items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """The cards as the save command takes them: the card of a known record keeps its
        ID, and what the source does not fill stays as people left it."""
        drafted = {record["key"]: card_id for card_id, record in self.records.items()}
        of_key: dict[str, str] = {}
        for item in items:
            row = self.known.get(item["key"])
            card_id = drafted.get(item["key"]) or (row and row["card_id"])
            if card_id:
                of_key[item["key"]] = str(card_id)
        keys = {
            str(item["card"].get("card_key") or self._made_key(item["key"]))
            for item in items
            if item["key"] not in of_key
        }
        existing = self.storage.cards_by_key(self.base_id, keys)
        sources = self.storage.sync_records_of_cards([str(row["id"]) for row in existing.values()])
        cards = self.storage.cards_by_id(
            str(self.scope.account_id),
            {*of_key.values(), *(str(r["id"]) for r in existing.values())},
        )
        raws = []
        for index, item in enumerate(items):
            card = {**item["card"]}
            key = str(card.pop("card_key", None) or self._made_key(item["key"]))
            card_id, owned = of_key.get(item["key"]), True
            if card_id:
                owned = bool((self.known.get(item["key"]) or {"owned": True})["owned"])
                if card_id in self.records:
                    owned = bool(self.records[card_id]["owned"])
            elif key in existing:
                card_id = str(existing[key]["id"])
                owned = self._takes_over(sources.get(card_id), key, f"cards[{index}].card_key")
            row = cards.get(card_id or "")
            current = int((row or {}).get("published_revision") or 0)
            before = self.rows.get(card_id or "") or (
                self.storage.revision(str(card_id), current) if current else None
            )
            kept = {
                name: value
                for name, value in ((before or {}).get("content_jsonb") or {}).items()
                if name != "entity_type"
            }
            if "relations" in kept:
                # Links to cards a run cannot see stay by themselves.
                kept["relations"] = self._visible(kept["relations"])
            identity = {"card_id": card_id} if card_id else {"card_key": key}
            raws.append({**kept, **card, **identity, "base_revision": current})
            item["owned"] = owned  # type: ignore[index]
        return raws

    def _visible(self, links: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        targets = self.storage.cards_by_id(
            str(self.scope.account_id), {str(link["card_id"]) for link in links}
        )
        return [
            link
            for link in links
            if str(link["card_id"]) in targets
            and can_see_card(self.scope, targets[str(link["card_id"])])
        ]

    def _made_key(self, record_key: str) -> str:
        """The key of a card whose author named no column for it."""
        key = "-".join(f"{self.set}-{record_key}".replace("/", "-").split())
        return key if valid_card_key(key) else hashlib.sha256(key.encode()).hexdigest()[:32]

    def _takes_over(self, source: Row | None, key: str, path: str) -> bool:
        """Whether this set may also unpublish a card that existed before."""
        if source is None:
            return False
        same = (source["workflow_id"], source["sync_set"]) == (self.workflow, self.set)
        # A source that has the record no more gives its card up.
        if source["workflow_name"] is not None and not same and not source["gone_at"]:
            message = (
                f"The card “{key}” is filled by the workflow “{source['workflow_name']}” "
                f"({source['sync_set']}). Give these cards another key"
            )
            _refuse(path, "other_source", message, reason="knowledge_card_of_another_source")
        return bool(source["owned"])

    def _returned(self) -> list[Row]:
        """The last text of the cards whose record came back as it was."""
        rows = []
        for key in self.comparison.get("returned") or ():
            known = self.known.get(str(key))
            if not known or not known["card_id"] or known["published_revision"]:
                continue
            card_id = str(known["card_id"])
            card = self.storage.card(self.base_id, card_id)
            row = self.storage.revision(card_id, int(known["last_revision"]))
            if card is None or row is None:
                continue
            rows.append(
                {
                    **row,
                    "card_key": card["card_key"],
                    "base_revision": 0,
                    "owner_user_id": card["owner_user_id"],
                    "change": "new",
                }
            )
            self.records[card_id] = {
                "key": str(key),
                "hash": known["source_hash"],
                "owned": known["owned"],
            }
        return rows

    def _refresh(self, sent: Collection[str]) -> None:
        """What waits in the draft is made for the present cards: a correction published
        meanwhile is replaced, as the editor warns, and does not stop every later run."""
        assert self.draft
        waiting = [row for card, row in self.rows.items() if card not in sent]
        cards = self.storage.cards_by_id(
            str(self.scope.account_id), {str(row["card_id"]) for row in waiting}
        )
        for row in waiting:
            current = int((cards.get(str(row["card_id"])) or {}).get("published_revision") or 0)
            if current != int(row["base_revision"]):
                self.storage.upsert_draft_card(self.draft["id"], {**row, "base_revision": current})

    def _held(self) -> bool:
        published = sum(
            1 for row in self.known.values() if row["owned"] and row["published_revision"]
        )
        return len(self.gone) * 100 > published * MAX_GONE_PERCENT

    def _counts(self, draft_id: str, skipped: int) -> dict[str, int]:
        rows = self.storage.draft_cards(draft_id) if draft_id else []
        cards = self.storage.cards_by_id(
            str(self.scope.account_id), {str(row["card_id"]) for row in rows}
        )
        counts = dict.fromkeys(("new", "changed", "unchanged"), 0)
        for row in rows:
            current = (cards.get(str(row["card_id"])) or {}).get("published_revision")
            before = self.storage.revision(row["card_id"], int(current)) if current else None
            change = (
                "new" if before is None else "unchanged" if same_card(before, row) else "changed"
            )
            counts[change] += 1
        return {**counts, "unpublished": len(self.gone), "skipped": skipped}

    def write(
        self,
        items: list[dict[str, Any]],
        completes: Mapping[str, Any] | None,
        skipped: Sequence[str],
    ) -> dict[str, Any]:
        self._drop_gone()
        kept = self._edited(items)
        raws = self._raw(items)
        returned = self._returned()
        if completes and not skipped:
            # A file whose rows are not all written is read again the next time.
            self._complete(completes)
        cards: tuple[dict[str, str], ...] = ()
        if raws:
            saved = save_into_draft(
                self.storage,
                self.scope,
                self.base,
                raws,
                draft_id=self.draft["id"] if self.draft else None,
                expected_revision=int(self.draft["revision"]) if self.draft else None,
                via=VIA,
                most=MAX_CARDS_PER_DRAFT,
            )
            cards = saved.cards
            for item, card in zip(items, cards, strict=True):
                self.records[card["card_id"]] = {
                    "key": item["key"],
                    "hash": item["hash"],
                    "owned": item["owned"],
                }
            self._remember_texts(items, saved.draft_id)
        if self.draft:
            self._refresh({card["card_id"] for card in cards})
        if raws:
            draft_id, revision = saved.draft_id, saved.revision
        elif self.draft:
            draft_id, revision = str(self.draft["id"]), int(self.draft["revision"]) + 1
        elif returned or self.gone:
            made = create_draft(self.storage, self.scope, self.base, [], via=VIA)
            draft_id, revision = made.draft_id, made.revision
        else:
            return self._nothing(len(skipped))
        for row in returned:
            self.storage.upsert_draft_card(draft_id, row)
            files = file_references(row["content_jsonb"]["sources"])
            self.storage.set_draft_files(draft_id, str(row["card_id"]), files)
        counts = self._counts(draft_id, len(skipped))
        if not self.gone and not any(counts[name] for name in ("new", "changed", "unchanged")):
            # All that waited here is gone from the source, or is back as it was.
            self.storage.update_draft(draft_id, {"status": "discarded"})
            return self._nothing(len(skipped))
        held = self._held()
        self.storage.update_draft(
            draft_id,
            {
                "revision": revision,
                "status": "submitted" if held else "open",
                "comment": "",
                "sync_jsonb": {
                    "workflow_id": self.workflow,
                    "set": self.set,
                    "records": self.records,
                    "gone": self.gone,
                    "completes": self.completes,
                    "held": held,
                },
            },
        )
        return {
            "status": "held" if held else "saved",
            "draft_id": draft_id,
            "base_id": self.base_id,
            "revision": revision,
            "counts": counts,
            "cards": list(cards),
            "skipped": list(skipped),
            # Corrected by a person in the waiting draft, and left like that.
            "kept": kept,
        }

    def _complete(self, item: Mapping[str, Any]) -> None:
        record = {
            "set": str(item.get("sync_set") or ""),
            "key": str(item.get("key") or ""),
            "hash": str(item.get("hash") or ""),
        }
        if not all(record.values()):
            _refuse("completes", "invalid", "Give one record of another Compare")
        others = [
            other
            for other in self.completes
            if (other["set"], other["key"]) != (record["set"], record["key"])
        ]
        self.completes = [*others, record]

    def _nothing(self, skipped: int) -> dict[str, Any]:
        """Nothing to review, but a file that was read is remembered."""
        remember(self.storage, self.base_id, self.workflow, self.completes)
        counts = dict.fromkeys(("new", "changed", "unchanged", "unpublished"), 0)
        return {
            "status": "nothing",
            "draft_id": "",
            "base_id": self.base_id,
            "revision": 0,
            "counts": {**counts, "skipped": skipped},
            "cards": [],
            "skipped": [],
            "kept": [],
        }


def save_changes(
    session: StorageSession,
    scope: RunScope,
    base_id: str,
    comparison: Any,
    items: list[dict[str, Any]],
    *,
    completes: Mapping[str, Any] | None = None,
    skipped: Sequence[str] = (),
) -> dict[str, Any]:
    """Save the difference. ``items`` are the records to write, each with its ``card``;
    ``skipped`` are those a model gave no text for, which the next run tries again.

    A set has one unfinished draft, which always holds everything that is not published yet:
    a later run adds to it, so a record is never described twice."""
    if not isinstance(comparison, Mapping):
        _refuse("comparison", "invalid", "Give the result of Compare")
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=True)
        return _Changes(storage, scope, base, comparison).write(items, completes, skipped)


def held_draft(session: StorageSession, base_id: str, draft_id: str) -> bool:
    """Whether the draft waits for an administrator because too many records are gone."""
    with session() as storage:
        draft = storage.draft(base_id, draft_id)
    return bool(draft and (draft["sync_jsonb"] or {}).get("held"))


__all__ = [
    "MAX_GONE_PERCENT",
    "compare",
    "held_draft",
    "save_changes",
    "source_hash",
]
