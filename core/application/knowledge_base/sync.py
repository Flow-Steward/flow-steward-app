"""Cards made from the records of another system: a database, a price list, a folder
(ADR 0086 §12).

A workflow compares what the system has now with what its cards were made from, writes only
the difference into one draft, and publishes it. A set is the records one workflow reads
from one place. It never unpublishes a card that it did not create.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import open_base
from core.application.knowledge_base.draft_saving import (
    MAX_CARDS_PER_DRAFT,
    create_draft,
    save_into_draft,
)
from core.application.knowledge_base.labels import LabelRules
from core.application.knowledge_base.models import (
    FieldError,
    card_from_row,
    file_references,
    same_card,
    valid_card_key,
    validation_failed,
)
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.sync_originals import move_originals, with_newer
from core.application.knowledge_base.sync_records import emptied, remember, withdrawn_by_person

MAX_RECORD_KEY = 500
#: More missing records than this, in percent of the set, look like a broken source. The
#: draft then waits for an administrator.
MAX_GONE_PERCENT = 20
VIA = "workflow"
#: Categories and tags of the source that the result of a step names.
MAX_UNKNOWN_LABELS = 50
#: How far the clock of a source may be ahead of ours. A state from the future would make
#: every later run late, and nobody could take that back.
CLOCK_DIFFERENCE = timedelta(hours=1)
#: Which state of the system was read is what the workflow says, not a text to correct.
_READ = frozenset({"revision", "studied_on"})
#: The column with the row of the sheet, which a table step adds when it is asked to.
ROW_NUMBER = "_row"


def _refuse(
    path: str, code: str, message: str, *, reason: str = "knowledge_step_invalid"
) -> NoReturn:
    raise validation_failed([FieldError(path, code, message)], code=reason)


def source_hash(record: Mapping[str, Any], columns: Sequence[str] = (), version: str = "") -> str:
    """Whether a record changed in its system, by the whole row or by the named columns."""
    # A row that only moved in its sheet is the same record.
    names = columns or [name for name in record if name != ROW_NUMBER]
    values = {name: record.get(name) for name in names}
    described = values.get("standard")
    manifest = described.get("manifest") if isinstance(described, Mapping) else None
    if version and isinstance(manifest, Mapping) and "revision" in manifest:
        # Two tags of one commit are two names of the same state.
        values["standard"] = {**described, "manifest": {**manifest, "revision": version}}
    text = json.dumps(values, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _parts(card: Mapping[str, Any]) -> list[str]:
    """The names of what a model wrote: a text, or one value of a described card."""
    parts = [name for name in ("title", "description", "categories", "tags") if name in card]
    parts += [f"fields.{key}" for key in card.get("fields") or {}]
    described = card.get("standard")
    described = described if isinstance(described, Mapping) else {}
    parts += [f"standard.{key}" for key in described.get("fields") or {}]
    return parts + [
        f"manifest.{key}" for key in described.get("manifest") or {} if key not in _READ
    ]


def _part(row: Row, part: str) -> Any:
    """What a stored card says there."""
    group, _, key = part.partition(".")
    if group in {"standard", "manifest"}:
        inside = "fields" if group == "standard" else group
        return ((row.get("standard_jsonb") or {}).get(inside) or {}).get(key)
    if key:
        return (row.get("fields_jsonb") or {}).get(key)
    return row["content_jsonb"].get(part)


def _part_hash(row: Row, part: str) -> str:
    value = _part(row, part)
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _without(card: Mapping[str, Any], parts: Collection[str], row: Row) -> dict[str, Any]:
    """The card without these parts, so that they stay as they are in the draft."""
    left = {name: value for name, value in card.items() if name not in parts}
    for name in ("fields", "standard"):
        inside = left.get(name)
        if not isinstance(inside, Mapping):
            continue
        values = inside if name == "fields" else inside.get("fields") or {}
        values = {key: value for key, value in values.items() if f"{name}.{key}" not in parts}
        left[name] = values if name == "fields" else {**inside, "fields": values}
    studied = [part for part in parts if part.startswith("manifest.")]
    if studied:
        # A manifest is saved as a whole.
        now = {part.partition(".")[2]: _part(row, part) for part in studied}
        left["standard"] = {**left["standard"], "manifest": {**left["standard"]["manifest"], **now}}
    return left


def _as_published(before: Row, row: Row, parts: Collection[str], edited: Collection[str]) -> Row:
    """The card that puts these parts of a draft back to what is published."""
    card: dict[str, Any] = {}
    for part in parts:
        group, _, key = part.partition(".")
        if group == "manifest" or part in edited:
            continue
        if group == "standard":
            card.setdefault("standard", {}).setdefault("fields", {})[key] = _part(before, part)
        elif key:
            card.setdefault("fields", {})[key] = _part(before, part)
        else:
            card[part] = _part(before, part)
    studied = (before.get("standard_jsonb") or {}).get("manifest")
    if studied:
        by_hand = [part for part in edited if part.startswith("manifest.")]
        now = {part.partition(".")[2]: _part(row, part) for part in by_hand}
        card.setdefault("standard", {})["manifest"] = {**studied, **now}
    return card


def _moment(value: Any) -> str:
    """When the source was like that, in one form that can be compared as text."""
    text = str(value or "").strip()
    if not text:
        return ""
    # “2026-12-22 10:00:00 UTC” and “… +0200” are how some services write it.
    text = re.sub(r"\s+UTC$", "+00:00", text)
    text = re.sub(r"\s+(?=[+-]\d\d:?\d\d$)", "", text)
    try:
        moment = datetime.fromisoformat(text)
        moment = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):
        _refuse("as_of", "invalid", "This is not a date and time, such as 2026-12-22T10:00:00Z")
    if moment > datetime.now(UTC) + CLOCK_DIFFERENCE:
        when = moment.isoformat(sep=" ", timespec="minutes").replace("+00:00", " UTC")
        _refuse(
            "as_of",
            "in_future",
            f"The source gave a time in the future, {when}. Nothing was compared or saved. "
            "Check the clock of the source, and send the time with its time zone",
        )
    return moment.isoformat(timespec="microseconds")


def _version(value: Any, as_of: str) -> str:
    """Which state of the source it is. The time alone cannot tell two of them apart."""
    version = str(value or "").strip()
    if bool(version) != bool(as_of):
        _refuse(
            "source_version" if as_of else "as_of",
            "required",
            "Give as_of and source_version together: when the source was like that, and what "
            "names this state of it, such as the full hash of a commit",
        )
    if len(version) > MAX_RECORD_KEY:
        _refuse("source_version", "invalid", f"This is longer than {MAX_RECORD_KEY} characters")
    return version


def _place_in_time(as_of: str, version: str, newest: tuple[str, str]) -> str:
    """Whether a state may still be written: “late” after a newer one was handled, “conflict”
    when another one with the same time was. Nobody can say then which of the two is newer."""
    if not as_of or as_of > newest[0]:
        return ""
    if as_of < newest[0]:
        return "late"
    return "" if version == newest[1] else "conflict"


def _keyed(
    records: Sequence[Any], key_column: str, columns: Sequence[str], version: str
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
        now = source_hash(record, columns, version)
        found[key] = {"index": index, "record": dict(record), "hash": now}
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
    if known is not None and withdrawn_by_person(known):
        # The source does not bring the card back, also not in a draft that was waiting.
        return "withdrawn"
    if waits:
        return "waiting" if waits["hash"] == now else "changed"
    if known is None:
        return "new"
    if known["source_hash"] != now:
        return "changed"
    return "returned" if known["gone_at"] and not known["published_revision"] else "unchanged"


def _whole_numbers(record: Mapping[str, Any]) -> dict[str, Any]:
    """Those of a row's values that can be its row or page in a file."""
    return {
        name: value
        for name, value in record.items()
        if (isinstance(value, int) and not isinstance(value, bool))
        or (isinstance(value, str) and value.isdecimal() and len(value) <= 7)
    }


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
    as_of = _moment(request.get("as_of"))
    version = _version(request.get("source_version"), as_of)
    columns = list(request.get("compare_by") or ())
    by_key = _keyed(records, str(request.get("record_key") or ""), columns, version)
    unfinished: list[str] = []
    if request.get("earlier") is not None:
        if not isinstance(request["earlier"], list):
            _refuse("earlier", "invalid", "The earlier records are not a list of rows")
        before = {
            str(row.get(str(request.get("record_key")))).strip(): source_hash(row, columns, version)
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
    replaces = request.get("replace_waiting") is True and not full
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        rows = storage.sync_records(base_id, workflow, sync_set, None if full else list(by_key))
        waiting = _waiting(storage.sync_drafts(base_id, workflow), sync_set)
        cards = {str(row["card_id"]) for row in (*rows, *waiting.values()) if row["card_id"]}
        from_files = storage.cards_from_files(cards)
        files = {} if in_parts else storage.sets_of_files(base_id, workflow, sync_set)
        newest = storage.newest_sync(base_id, workflow, sync_set) if as_of else ("", "")
    place = _place_in_time(as_of, version, newest)
    known = {str(row["record_key"]): row for row in rows}
    counts = dict.fromkeys(
        ("new", "changed", "unchanged", "gone", "returned", "waiting", "withdrawn", "unfinished"),
        0,
    )
    to_write, returned, unchanged = [], [], []
    # The rows of files that are in the folder no more: a file that replaces one of them, such
    # as the list of the next month, may continue their cards.
    given_up = sorted(rows_set for file, rows_set in files.items() if file not in seen)
    for key, item in by_key.items():
        if key in unfinished:
            counts["unfinished"] += 1
            continue
        state = _state(known.get(key), waiting.get(key), item["hash"])
        counts[state] += 1
        if state in {"new", "changed"}:
            to_write.append({"key": key, "sync_set": sync_set, "change": state, **item})
            if given_up:
                to_write[-1]["given_up"] = given_up
        elif state == "returned":
            returned.append(key)
        elif state in {"unchanged", "waiting"}:
            card_id = (waiting.get(key) or known[key])["card_id"]
            if card_id and str(card_id) in from_files:
                numbers = _whole_numbers(item["record"])
                unchanged.append({"key": key, "index": item["index"], "record": numbers})
    gone: set[str] = set()
    if full:
        published = {
            key for key, row in known.items() if row["owned"] and row["published_revision"]
        }
        gone = (published | {key for key, row in waiting.items() if row["card_id"]}) - set(seen)
        counts["gone"] = len(gone)
    taken_back = sorted(
        key for key, row in waiting.items() if replaces and row["card_id"] and key not in seen
    )
    counts["taken_back"] = len(taken_back)
    return {
        "base_id": base_id,
        "sync_set": sync_set,
        "workflow_id": workflow,
        "full_list": full,
        "counts": counts,
        # How many records a step with a model would have to describe.
        "to_write": to_write,
        "returned": returned,
        # Cards that name a file: when its newer version is saved, their reference moves to it.
        "unchanged": unchanged,
        "gone": sorted(gone),
        # They wait in the draft and the source differs there no more.
        "taken_back": taken_back,
        "replace_waiting": replaces,
        # When the source was like that and which state it was, whether a newer one was handled
        # before, or another one with the same time, and which one that was.
        "as_of": as_of,
        "source_version": version,
        "late": place == "late",
        "conflict": place == "conflict",
        "handled_version": newest[1],
        # Given to the next Compare when a long source is read in parts.
        "seen": seen,
        # One of these parts: only the comparison after them knows that a file was read whole.
        "part": "seen" in request and not full,
        # Changed between two readings. The next run looks at them again.
        "unfinished": unfinished,
    }


def _named_once(labels: Mapping[str, Sequence[str]]) -> list[str]:
    found = {label.casefold(): label for card in labels.values() for label in card}
    return sorted(found.values(), key=str.casefold)


def _by_hand(row: Row, written: Mapping[str, str]) -> dict[str, str]:
    """The parts a person changed since the workflow wrote them, with its marks."""
    return {part: was for part, was in written.items() if _part_hash(row, part) != was}


def corrected_by_person(storage: KnowledgeStorage, draft: Row) -> bool:
    """Whether a person changed what a workflow left in this draft."""
    if draft["arrived_via"] != VIA:
        return True
    records = (draft["sync_jsonb"] or {}).get("records") or {}
    return any(
        _by_hand(row, (records.get(str(row["card_id"])) or {}).get("written") or {})
        for row in storage.draft_cards(str(draft["id"]))
    )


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
        self.as_of = _moment(comparison.get("as_of"))
        self.version = _version(comparison.get("source_version"), self.as_of)
        self.newest = storage.newest_sync(self.base_id, self.workflow, self.set)
        self.records: dict[str, dict[str, Any]] = dict(sync.get("records") or {})
        self.gone: dict[str, str] = dict(sync.get("gone") or {})
        self.completes: list[dict[str, Any]] = list(sync.get("completes") or ())
        #: Sets of this workflow whose file is gone. Their cards may continue in this one.
        self.given_up: set[str] = set()
        self.part = comparison.get("part") is True
        #: Where the unchanged row of a published card is in the newer original.
        self.moved: dict[str, dict[str, Any]] = dict(sync.get("moved") or {})
        #: Records that left the draft because the source took them back.
        self.taken_back: list[str] = []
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
            edited = _by_hand(row, written)
            item["written"], item["edited"] = written, edited
            if edited:
                item["card"] = _without(item["card"], edited, row)
                kept.append({"card_key": row["card_key"], "parts": sorted(edited)})
        return kept

    def _taken_back(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """What waits here and the source has as it is published. It leaves the draft, and
        only what a person changed in it stays: the cards to save for that, and their names."""
        if not self.comparison.get("replace_waiting"):
            return [], []
        seen = set(self.comparison.get("seen") or ())
        waiting = {
            card_id: record
            for card_id, record in self.records.items()
            if record["key"] not in seen and card_id in self.rows
        }
        self.taken_back = sorted(record["key"] for record in waiting.values())
        cards = self.storage.cards_by_id(str(self.scope.account_id), set(waiting))
        published = self.storage.revisions_of(
            {
                card_id: int(card["published_revision"])
                for card_id, card in cards.items()
                if card["published_revision"]
            }
        )
        back: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        for card_id, record in waiting.items():
            row, before = self.rows[card_id], published.get(card_id)
            written = record.get("written") or {}
            edited = _by_hand(row, written)
            if edited:
                kept.append({"card_key": row["card_key"], "parts": sorted(edited)})
            if before is None:
                if not edited:
                    self._leave(card_id)
                continue
            # The hash of no record: when the source differs there again, it is written again.
            again = {"key": record["key"], "hash": "taken-back", "index": 0, "authored": {}}
            card = _as_published(before, row, {*written, *record.get("sent", ())}, edited)
            back.append({**again, "card": card, "written": edited, "edited": edited})
        return back, kept

    def _leave(self, card_id: str) -> None:
        assert self.draft
        self.storage.delete_draft_cards(self.draft["id"], {card_id})
        self.rows.pop(card_id, None)
        self.records.pop(card_id, None)

    def _drop_unchanged(self, back: Sequence[Mapping[str, Any]]) -> set[str]:
        """Those of them in which nobody had changed anything."""
        keys = {item["key"] for item in back}
        ids = {card_id for card_id, record in self.records.items() if record["key"] in keys}
        rows = {str(row["card_id"]): row for row in self.storage.draft_cards(self.draft["id"])}
        cards = self.storage.cards_by_id(str(self.scope.account_id), ids)
        published = self.storage.revisions_of(
            {card_id: int(card["published_revision"]) for card_id, card in cards.items()}
        )
        same = {card_id for card_id in ids if same_card(published[card_id], rows[card_id])}
        for card_id in same:
            self._leave(card_id)
        return same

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
        """Take out what the source has no more, what it has again, and what a person
        withdrew while it waited here."""
        seen = set(self.comparison.get("seen") or ())
        missing = set(self.comparison.get("gone") or ())
        withdrawn = {key for key, row in self.known.items() if withdrawn_by_person(row)}
        doomed = {
            card for card, record in self.records.items() if record["key"] in missing | withdrawn
        }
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
        published = self.storage.revisions_of(
            {
                card_id: int(row["published_revision"])
                for card_id, row in cards.items()
                if row["published_revision"] and card_id not in self.rows
            }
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
            before = self.rows.get(card_id or "") or published.get(card_id or "")
            if item.get("original"):
                # The file is what the workflow says; a link that a person added stays.
                kept = ((before or {}).get("content_jsonb") or {}).get("sources") or ()
                links = [link for link in kept if not link.get("file_id")]
                card["sources"] = [*card["sources"], *links]
            identity = {"card_id": card_id} if card_id else {"card_key": key}
            raws.append({**card, **identity, "base_revision": current})
            item["owned"] = owned  # type: ignore[index]
        return raws

    def _made_key(self, record_key: str) -> str:
        """The key of a card whose author named no column for it."""
        key = "-".join(f"{self.set}-{record_key}".replace("/", "-").split())
        return key if valid_card_key(key) else hashlib.sha256(key.encode()).hexdigest()[:32]

    def _takes_over(self, source: Row | None, key: str, path: str) -> bool:
        """Whether this set may also unpublish a card that existed before."""
        if source is None:
            return False
        same = source["workflow_id"] == self.workflow and source["sync_set"] in {
            self.set,
            *self.given_up,
        }
        # A source that has the record no more gives its card up.
        if source["workflow_name"] is not None and not same and not source["gone_at"]:
            message = (
                f"The card “{key}” is filled by the workflow “{source['workflow_name']}” "
                f"({source['sync_set']}). Give these cards another key"
            )
            _refuse(path, "other_source", message, reason="knowledge_card_of_another_source")
        return bool(source["owned"])

    def _last_texts(self, keys: Sequence[str]) -> dict[str, Row]:
        """The last text, by record, of the cards that were unpublished with their record."""
        gone = {
            key: self.known[key]
            for key in keys
            if key in self.known
            and self.known[key]["card_id"]
            and self.known[key]["gone_at"]
            and not self.known[key]["published_revision"]
        }
        wanted = {str(row["card_id"]): int(row["last_revision"] or 0) for row in gone.values()}
        texts = self.storage.revisions_of(wanted)
        cards = self.storage.cards_by_id(str(self.scope.account_id), set(wanted))
        labels = LabelRules(self.base)
        found = {}
        for key, known in gone.items():
            card_id = str(known["card_id"])
            if card_id in texts and card_id in cards:
                text = texts[card_id]
                # What was renamed or deleted meanwhile would stop the whole draft.
                available = labels.available(text["type_id"], text["content_jsonb"])
                card = replace(card_from_row(text), **available)
                found[key] = {
                    **text,
                    "content_jsonb": card.content(),
                    "content_hash": card.content_hash(),
                    "card_key": cards[card_id]["card_key"],
                    "base_revision": 0,
                    "owner_user_id": cards[card_id]["owner_user_id"],
                    "change": "new",
                }
        return found

    def _store_texts(self, draft_id: str, rows: Sequence[Row]) -> None:
        if rows:
            self.storage.upsert_draft_cards(draft_id, rows)
            self.storage.set_files_of_draft(
                draft_id,
                {
                    str(row["card_id"]): file_references(row["content_jsonb"]["sources"])
                    for row in rows
                },
            )

    def _take_back(self, items: Sequence[Mapping[str, Any]]) -> None:
        """A record that came back with other values continues the card it had, with all that
        people had added to it, and does not start a new one from its columns."""
        rows = [
            row
            for row in self._last_texts([item["key"] for item in items]).values()
            if str(row["card_id"]) not in self.rows
        ]
        if not rows:
            return
        if self.draft is None:
            made = create_draft(self.storage, self.scope, self.base, [], via=VIA)
            self.draft = self.storage.draft(self.base_id, made.draft_id)
        assert self.draft
        self._store_texts(str(self.draft["id"]), rows)
        self.rows.update({str(row["card_id"]): row for row in rows})

    def _returned(self) -> list[Row]:
        """The last text of the cards whose record came back as it was."""
        rows = self._last_texts([str(key) for key in self.comparison.get("returned") or ()])
        for key, row in rows.items():
            known = self.known[key]
            self.records[str(row["card_id"])] = {
                "key": key,
                "hash": known["source_hash"],
                "owned": known["owned"],
            }
        return list(rows.values())

    def _move(self, moved: Mapping[str, Mapping[str, Any]]) -> bool:
        """The original has a newer version in which these records are as they were. Whether
        a card of the draft now names it."""
        drafted = {record["key"]: card_id for card_id, record in self.records.items()}
        waiting = []
        for key, original in moved.items():
            row = self.rows.get(drafted.get(key, ""))
            if row is not None:
                sources = with_newer(row["content_jsonb"].get("sources") or (), original)
                if sources:
                    row["content_jsonb"] = {**row["content_jsonb"], "sources": sources}
                    waiting.append(row)
            elif (self.known.get(key) or {}).get("published_revision"):
                self.moved[str(self.known[key]["card_id"])] = dict(original)
        if self.draft:
            self._store_texts(str(self.draft["id"]), waiting)
        return bool(waiting)

    def _refresh(self, sent: Collection[str]) -> bool:
        """What waits in the draft is made for the present cards: a correction published
        meanwhile is replaced, as the editor warns, and does not stop every later run.
        Whether a card had to be made for another version."""
        assert self.draft
        waiting = [row for card, row in self.rows.items() if card not in sent]
        cards = self.storage.cards_by_id(
            str(self.scope.account_id), {str(row["card_id"]) for row in waiting}
        )
        moved_on = False
        for row in waiting:
            current = int((cards.get(str(row["card_id"])) or {}).get("published_revision") or 0)
            if current != int(row["base_revision"]):
                self.storage.upsert_draft_card(self.draft["id"], {**row, "base_revision": current})
                moved_on = True
        return moved_on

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
        published = self.storage.revisions_of(
            {
                card_id: int(card["published_revision"])
                for card_id, card in cards.items()
                if card["published_revision"]
            }
        )
        counts = dict.fromkeys(("new", "changed", "unchanged"), 0)
        for row in rows:
            before = published.get(str(row["card_id"]))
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
        moved: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        # Meanwhile another run may have saved a newer state of the source.
        if place := _place_in_time(self.as_of, self.version, self.newest):
            return self._nothing(len(skipped), refused=place)
        self.given_up = {str(name) for name in (completes or {}).get("given_up") or ()}
        self._drop_gone()
        changed = self._move(moved)
        back, kept = self._taken_back()
        kept = [*self._edited(items), *kept]
        items = [*items, *back]
        self._take_back(items)
        raws = self._raw(items)
        returned = self._returned()
        if completes and not skipped and not self.part:
            # A file whose rows are not all written is read again the next time.
            self._complete(completes)
        cards: tuple[dict[str, str], ...] = ()
        unknown: list[str] = []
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
                leave_unknown_labels=True,
            )
            cards = saved.cards
            unknown = _named_once(saved.unknown_labels)
            for item, card in zip(items, cards, strict=True):
                self.records[card["card_id"]] = {
                    "key": item["key"],
                    "hash": item["hash"],
                    "owned": item["owned"],
                }
                if self.comparison.get("replace_waiting"):
                    # So that all of it can be taken back, also what is no text.
                    self.records[card["card_id"]]["sent"] = _parts(item["card"])
            self._remember_texts(items, saved.draft_id)
            if back:
                same = self._drop_unchanged(back)
                cards = tuple(card for card in cards if card["card_id"] not in same)
        if self.draft and self._refresh({card["card_id"] for card in cards}):
            changed = True
        if raws:
            draft_id, revision = saved.draft_id, saved.revision
        elif self.draft:
            draft_id, revision = str(self.draft["id"]), int(self.draft["revision"]) + 1
        elif returned or self.gone:
            made = create_draft(self.storage, self.scope, self.base, [], via=VIA)
            draft_id, revision = made.draft_id, made.revision
        else:
            return self._nothing(len(skipped))
        self._store_texts(draft_id, returned)
        counts = self._counts(draft_id, len(skipped))
        if not self.gone and not any(counts[name] for name in ("new", "changed", "unchanged")):
            # All that waited here is gone from the source, or is back as it was.
            sync = {"workflow_id": self.workflow, "set": self.set, **self._state()}
            values = {"status": "discarded", "sync_jsonb": emptied(sync)}
            self.storage.update_draft(draft_id, values)
            return self._nothing(len(skipped))
        held = self._held()
        sync = {
            "workflow_id": self.workflow,
            "set": self.set,
            "records": self.records,
            "gone": self.gone,
            "completes": self.completes,
            "moved": self.moved,
            "held": held,
            **self._state(),
        }
        before = (self.draft or {}).get("sync_jsonb") or {}
        no_state = {"as_of": "", "source_version": ""}
        same = {**before, **no_state} == {**sync, **no_state}
        if self.draft and same and not (raws or returned or changed):
            # Whoever looks at the draft now loses nothing: only how new it is was written down.
            revision = int(self.draft["revision"])
            self.storage.update_draft(draft_id, {"sync_jsonb": sync})
        else:
            status = "submitted" if held else "open"
            values = {"revision": revision, "status": status, "comment": "", "sync_jsonb": sync}
            self.storage.update_draft(draft_id, values)
        return {
            "status": "held" if held else "saved",
            "draft_id": draft_id,
            "base_id": self.base_id,
            "revision": revision,
            "counts": counts,
            "cards": list(cards),
            "skipped": list(skipped),
            "taken_back": self.taken_back,
            # Corrected by a person in the waiting draft, and left like that.
            "kept": kept,
            # Left out of the cards: an administrator adds them to the base or renames them there.
            "unknown_labels": unknown[:MAX_UNKNOWN_LABELS],
            "handled_version": self._state()["source_version"],
        }

    def _state(self) -> dict[str, str]:
        """The newest state of the source that is known now. A comparison without a time says
        nothing about it."""
        as_of, version = (self.as_of, self.version) if self.as_of else self.newest
        return {"as_of": as_of, "source_version": version}

    def _complete(self, item: Mapping[str, Any]) -> None:
        record = {
            "set": str(item.get("sync_set") or ""),
            "key": str(item.get("key") or ""),
            "hash": str(item.get("hash") or ""),
            "rows_set": self.set,
        }
        if not all(record.values()):
            _refuse("completes", "invalid", "Give one record of another Compare")
        others = [
            other
            for other in self.completes
            if (other["set"], other["key"]) != (record["set"], record["key"])
        ]
        self.completes = [*others, record]

    def _nothing(self, skipped: int, *, refused: str = "") -> dict[str, Any]:
        """Nothing to review, but a file that was read is remembered, and cards that are the
        same in its newer version name that version. So is how new the source was, once all of
        it was looked at: an older state that comes later would bring a change back that is
        there no more. A late state of the source leaves all, and so does another one with the
        same time."""
        if not refused:
            move_originals(self.storage, self.base, self.moved)
            remember(self.storage, self.base_id, self.workflow, self.completes)
            whole = not (self.part or skipped or self.comparison.get("unfinished"))
            if self.as_of and whole:
                self.storage.put_newest_sync(
                    self.base_id, self.workflow, self.set, self.as_of, self.version
                )
        counts = dict.fromkeys(("new", "changed", "unchanged", "unpublished"), 0)
        return {
            "status": refused or "nothing",
            "draft_id": "",
            "base_id": self.base_id,
            "revision": 0,
            "counts": {**counts, "skipped": skipped},
            "cards": [],
            "skipped": [],
            "taken_back": [] if refused else self.taken_back,
            "kept": [],
            "unknown_labels": [],
            "handled_version": self.newest[1] if refused else self._state()["source_version"],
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
    moved: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Save the difference. ``items`` are the records to write, each with its ``card``;
    ``skipped`` are those a model gave no text for, which the next run tries again.
    ``moved`` says by record where an unchanged one is in the newer original.

    A set has one unfinished draft, which always holds everything that is not published yet:
    a later run adds to it, so a record is never described twice."""
    if not isinstance(comparison, Mapping):
        _refuse("comparison", "invalid", "Give the result of Compare")
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=True)
        return _Changes(storage, scope, base, comparison).write(
            items, completes, skipped, moved or {}
        )


def held_draft(session: StorageSession, base_id: str, draft_id: str) -> bool:
    """Whether the draft waits for an administrator because too many records are gone."""
    with session() as storage:
        draft = storage.draft(base_id, draft_id)
    return bool(draft and (draft["sync_jsonb"] or {}).get("held"))


__all__ = [
    "MAX_GONE_PERCENT",
    "ROW_NUMBER",
    "compare",
    "corrected_by_person",
    "held_draft",
    "save_changes",
    "source_hash",
]
