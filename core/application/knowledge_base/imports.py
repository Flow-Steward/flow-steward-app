"""A file of prepared cards becomes a draft (ADR 0086 §6, §11).

The user's own assistant reads the original, whatever it is, and writes one card per line:
docs/standards/knowledge-cards-file.md. Core reads no spreadsheets and maps no columns; it
checks every line, finds the card it is about and says what would change. Nothing is
published here, and the file is not kept.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.batches import Batch, batch_view, load_batch, without_lines
from core.application.knowledge_base.draft_saving import (
    MAX_CARDS_PER_DRAFT,
    Save,
    arrived_via,
    create_draft,
    drafted_changes,
    store_cards,
    touch_draft,
)
from core.application.knowledge_base.drafts import (
    OPEN_STATUSES,
    known_card_keys,
    require_open,
    require_seen_revision,
    visible_draft,
)
from core.application.knowledge_base.matching import LineError, Matcher
from core.application.knowledge_base.models import (
    NOT_STORABLE,
    FieldError,
    card_from_row,
    has_nul,
    is_uuid,
    validate_card,
    validation_failed,
    without_nul,
)
from core.application.knowledge_base.proposals import proposal_views, stored_proposals
from core.application.knowledge_base.schema import publication_problems
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import standard_problems
from core.application.management.scope import ScopeContext

#: Characters are at most four bytes, and a card of ordinary length has well under 2 KB.
MAX_FILE_BYTES = 50 * 1024 * 1024
#: Errors of one line that are kept and shown, and lines that one answer names.
MAX_LINE_ERRORS = 20
MAX_ANSWERED_LINES = 100
_SETTINGS = frozenset({"type", "key", "exported_on", "leave_out", "proposals"})
_INVALID = "knowledge_cards_file_invalid"
_WHERE = re.compile(r"cards\[(\d+)\]\.?")


@dataclass(frozen=True, slots=True)
class Line:
    number: int
    raw: dict[str, Any] = field(default_factory=dict)
    error: str = ""


@dataclass(frozen=True, slots=True)
class PreparedFile:
    lines: tuple[Line, ...] = ()
    #: What the optional first line says about all of them.
    type_name: str = ""
    key: tuple[str, ...] = ()
    exported_on: str = ""
    leave_out: frozenset[int] = frozenset()
    proposals: Mapping[str, Any] | None = None
    sha256: str = ""


def _refuse(path: str, code: str, message: str) -> Exception:
    return validation_failed([FieldError(path, code, message)], code=_INVALID)


def _constant(name: str) -> None:
    raise ValueError(f"{name} is not a value")


def _read_line(number: int, text: str) -> Line:
    try:
        value = json.loads(text, parse_constant=_constant)
    except (ValueError, RecursionError):
        return Line(number, error="The line is not valid JSON")
    if not isinstance(value, dict):
        return Line(number, error="A card is expected: one JSON object in the line")
    if has_nul(value):
        return Line(number, without_nul(value), NOT_STORABLE)
    return Line(number, value)


def _settings(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise _refuse("file", "invalid", "The first line describes the file with an object")
    if unknown := sorted(set(raw) - _SETTINGS):
        message = f"Only {', '.join(sorted(_SETTINGS))} can be said about the file"
        raise _refuse(f"file.{unknown[0]}", "unknown_field", message)
    key = raw.get("key") or []
    key = [key] if isinstance(key, str) else key
    if not isinstance(key, list) or not all(isinstance(item, str) and item for item in key):
        raise _refuse("file.key", "invalid", "The key is the key of a field, or a list of them")
    exported = str(raw.get("exported_on") or "")
    if exported:
        try:
            exported = date.fromisoformat(exported).isoformat()
        except ValueError:
            message = "A date like 2027-01-31 is expected"
            raise _refuse("file.exported_on", "invalid", message) from None
        # A day more, for a sender whose tomorrow has begun.
        if exported > (date.today() + timedelta(days=1)).isoformat():
            raise _refuse("file.exported_on", "invalid", "The date of the file is in the future")
    left = raw.get("leave_out") or []
    if not isinstance(left, list) or not all(type(item) is int for item in left):
        raise _refuse("file.leave_out", "invalid", "Numbers of lines are expected")
    return {
        "type_name": str(raw.get("type") or "").strip(),
        "key": tuple(dict.fromkeys(key)),
        "exported_on": exported,
        "leave_out": frozenset(left),
        "proposals": raw.get("proposals") or None,
    }


def read_file(body: bytes) -> PreparedFile:
    """The lines of the file. One that cannot be read is reported like any other error; a
    file of another kind is refused as a whole."""
    if len(body) > MAX_FILE_BYTES:
        limit = MAX_FILE_BYTES // (1024 * 1024)
        raise _refuse("file", "too_large", f"The file is larger than {limit} MB. Split it")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _refuse("file", "not_text", _WRONG_KIND) from None
    lines = [
        _read_line(number, line)
        for number, line in enumerate(text.split("\n"), start=1)
        if line.strip()
    ]
    settings: dict[str, Any] = {}
    if lines and "file" in lines[0].raw:
        first = lines.pop(0).raw
        if beside := sorted(set(first) - {"file"}):
            message = 'The first line has only "file"; everything about the file is inside it'
            raise _refuse(beside[0], "unknown_field", message)
        settings = _settings(first["file"])
    if not any(line.raw for line in lines) and not settings.get("leave_out"):
        raise _refuse("file", "no_cards", _WRONG_KIND)
    if len(lines) > MAX_CARDS_PER_DRAFT:
        message = f"At most {MAX_CARDS_PER_DRAFT} cards in one file. Split it into several drafts"
        raise _refuse("file", "too_many", message)
    return PreparedFile(tuple(lines), **settings, sha256=hashlib.sha256(body).hexdigest())


_WRONG_KIND = (
    "This is not a file of prepared cards: text with one card, a JSON object, in each line. An "
    "assistant makes it from an Excel or PDF file"
)


class _Import:
    """One file against one base and, when it continues one, a draft."""

    def __init__(
        self,
        storage: KnowledgeStorage,
        scope: ScopeContext,
        base: Row,
        file: PreparedFile,
        *,
        via: str,
        draft: Row | None,
    ) -> None:
        self.scope, self.base, self.file, self.via, self.draft = scope, base, file, via, draft
        self.first = load_batch(storage, str(draft["id"]) if draft else None) is None
        batch = load_batch(storage, str(draft["id"]) if draft else None) or Batch()
        self.batch = without_lines(batch, file.leave_out)
        rows = storage.draft_cards(str(draft["id"])) if draft else []
        promised = [item for item in self.batch.problems if item["card_id"]]
        self.save = Save(
            storage, scope, base, rows, via, stored_proposals(draft), file.proposals, promised
        )
        if self.save.errors:
            raise validation_failed(self.save.errors, code=_INVALID)
        self.storage = self.save.storage
        self.rows = {str(row["card_id"]): row for row in rows}
        self.matcher = Matcher(
            self.storage,
            str(base["id"]),
            self.save.types,
            rows,
            type_name=file.type_name,
            key=file.key,
        )
        self.problems: dict[int, dict[str, Any]] = {}

    # -- lines ---------------------------------------------------------------------------

    def _numbered(self) -> list[Line]:
        """A line that corrects an earlier one names it; others continue the count."""
        result = []
        for line in self.file.lines:
            raw = dict(line.raw)
            named = raw.pop("line", None)
            number = self.batch.last_line + line.number
            if named is None:
                result.append(replace(line, number=number, raw=raw))
            elif type(named) is int and named > 0:
                result.append(replace(line, number=named, raw=raw))
            else:
                result.append(Line(number, raw, "line is the number of the line it corrects"))
        return result

    def _problem(self, line: Line, errors: Sequence[FieldError], **known: Any) -> None:
        self.problems[line.number] = {
            "line": line.number,
            "card_id": known.get("card_id") or "",
            "card_key": known.get("card_key") or str(line.raw.get("card_key") or "")[:200],
            "type_id": known.get("type_id"),
            "title": str(line.raw.get("title") or "")[:300],
            "errors": [error.view() for error in errors[:MAX_LINE_ERRORS]],
        }

    def _matched(self, lines: Sequence[Line]) -> list[tuple[Line, dict[str, Any]]]:
        """The lines with the card each is about, ready to be saved."""
        readable = [line for line in lines if not line.error]
        named = {str(line.raw.get("card_id") or "") for line in readable}
        self.storage.cards_by_id(str(self.scope.account_id), {i for i in named if is_uuid(i)})
        for line in lines:
            if line.error:
                self._problem(line, [FieldError("line", "invalid", line.error)])
        self.matcher.warm([line.raw for line in readable])
        found: list[tuple[Line, dict[str, Any], str]] = []
        renamed: dict[str, str] = {}
        for line in readable:
            try:
                match = self.matcher.match(line.raw)
            except LineError as exc:
                self._problem(line, exc.errors)
                continue
            raw = {**line.raw}
            if match.card_type is not None:
                raw["entity_type"] = match.card_type.name
            named = str(raw.get("card_key") or "").strip()
            if named and named != match.card_key:
                renamed[named] = match.card_key
            if match.card_key:
                raw["card_key"] = match.card_key
            found.append((line, raw, match.card_key or f"id:{raw.get('card_id')}"))
        if len(readable) > 1 and all(self._keyless(line) for line in readable):
            # One mistake about the whole file, not a draft full of errors.
            message = "Nothing says which card a line is about. Name the key fields of the type"
            raise _refuse("file.key", "required", message)
        found = self._without_repeats(found)
        published = [row for _line, raw, _key in found if (row := self._published(raw))]
        self.storage.revisions_of(
            {str(row["id"]): int(row["published_revision"]) for row in published}
        )
        return [(line, self._over_existing(raw, renamed)) for line, raw, _key in found]

    def _keyless(self, line: Line) -> bool:
        errors = self.problems.get(line.number, {}).get("errors") or [{}]
        return (errors[0].get("path"), errors[0].get("code")) == ("card_key", "required")

    def _without_repeats(
        self, found: Sequence[tuple[Line, dict[str, Any], str]]
    ) -> list[tuple[Line, dict[str, Any], str]]:
        """Two lines about one card: nobody can say which is right, so both are errors."""
        lines: dict[str, list[int]] = {}
        for line, _raw, key in found:
            lines.setdefault(key, []).append(line.number)
        single = []
        for line, raw, key in found:
            others = [str(number) for number in lines[key] if number != line.number]
            if not others:
                single.append((line, raw, key))
                continue
            word = "line" if len(others) == 1 else "lines"
            where = f"{word} {', '.join(others[:10])}"
            message = f"The same card is also in {where}. Send one of them"
            self._problem(line, [FieldError("card_key", "duplicate", message)], card_key=key)
        return single

    def _over_existing(self, raw: dict[str, Any], renamed: Mapping[str, str]) -> dict[str, Any]:
        """The line with the version it changes. What it does not name stays, as in every
        correction: a price list leaves the description a person wrote."""
        published = self._published(raw)
        if published is not None and str(raw.get("card_key") or "") not in self.save.rows_by_key:
            raw.setdefault("base_revision", int(published["published_revision"]))
        links = raw.get("relations")
        if renamed and isinstance(links, list):
            raw["relations"] = [
                {**link, "card_key": renamed.get(str(link.get("card_key")), link.get("card_key"))}
                if isinstance(link, Mapping) and link.get("card_key")
                else link
                for link in links
            ]
        return raw

    def _published(self, raw: Mapping[str, Any]) -> Row | None:
        """The published card the line is about."""
        card_id, key = str(raw.get("card_id") or ""), str(raw.get("card_key") or "")
        if card_id:
            row = self.storage.cards_by_id(
                str(self.scope.account_id), {card_id} if is_uuid(card_id) else ()
            ).get(card_id)
            row = row if row and str(row["base_id"]) == str(self.base["id"]) else None
        else:
            row = self.storage.cards_by_key(str(self.base["id"]), {key}).get(key)
        return row if row and row["published_revision"] else None

    # -- the result ----------------------------------------------------------------------

    def run(self) -> tuple[list[Row], Batch]:
        """The cards for the draft, and what the draft has to know about the file."""
        lines = self._numbered()
        matched = self._matched(lines)
        rows = self.save.check([raw for _line, raw in matched])
        wrong: dict[int, list[FieldError]] = {}
        for error in self.save.errors:
            where = _WHERE.match(error.path)
            assert where is not None, error.path
            path = error.path[where.end() :] or "card"
            wrong.setdefault(int(where.group(1)), []).append(
                FieldError(path, error.code, error.message)
            )
        good: list[Row] = []
        seen: set[str] = set()
        known_keys = known_card_keys(self.storage, str(self.base["id"]), [*rows.values()])
        known_keys |= set(self.save.ids)
        for index, (line, raw) in enumerate(matched):
            row = rows.get(index)
            errors = wrong.get(index, [])
            if row is not None and not errors:
                errors = self._incomplete(row, known_keys)
            if row is not None:
                seen.add(str(row["card_id"]))
            if errors or row is None:
                named = row or {"card_key": raw.get("card_key")}
                self._problem(line, errors, **{k: named.get(k) for k in _IDENTITY})
            else:
                good.append(row)
        kept = [row for row in good if not self._says_nothing_new(row)]
        return kept, self._batch(lines, good, kept, seen)

    def _incomplete(self, row: Row, known_keys: set[str]) -> list[FieldError]:
        """What would keep the card from being published is an error of its line now."""
        card_type = self.save.types.get(row["type_id"])
        errors = validate_card(card_from_row(row), publishing=True)
        errors += publication_problems(card_type, row["fields_jsonb"])
        return errors + standard_problems(row, known_keys)

    def _says_nothing_new(self, row: Row) -> bool:
        if row["change"] != "unchanged" or str(row["card_id"]) in self.rows:
            return False
        before = self.storage.revision(str(row["card_id"]), int(row["base_revision"]))
        # A newer original moves the card's reference, so such a card stays in the draft.
        return before is not None and (before["content_jsonb"].get("sources") or []) == (
            row["content_jsonb"].get("sources") or []
        )

    def _batch(
        self, lines: Sequence[Line], good: Sequence[Row], kept: Sequence[Row], seen: set[str]
    ) -> Batch:
        exported = self.file.exported_on or self.batch.exported_on
        numbers = {line.number for line in lines}
        keys = {str(row["card_key"]) for row in good}
        left = [
            item
            for item in self.batch.problems
            if item["line"] not in numbers and item["card_key"] not in keys
        ]
        newer = set(self.batch.newer)
        for row in kept:
            if exported and row["change"] == "changed" and self._later(row, exported):
                newer.add(str(row["card_id"]))
        missing = set(self.batch.missing)
        if self.first:
            missing = {card for cards in self.matcher.of_types.values() for card in cards}
            missing -= set(self.rows)
        last = max((self.batch.last_line + line.number for line in self.file.lines), default=0)
        return Batch(
            last_line=max(self.batch.last_line, last),
            unchanged=self.batch.unchanged + len(good) - len(kept),
            exported_on=exported,
            problems=(*left, *self.problems.values()),
            missing=frozenset(missing - seen),
            newer=frozenset(newer),
        )

    def _later(self, row: Row, exported: str) -> bool:
        before = self.storage.revision(str(row["card_id"]), int(row["base_revision"]))
        return before is not None and before["published_at"].date().isoformat() > exported


_IDENTITY = ("card_id", "card_key", "type_id")


def _answer(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    draft: Mapping[str, Any],
    rows: Sequence[Row],
    batch: Batch,
    *,
    repeated: bool = False,
) -> dict[str, Any]:
    """What the assistant is told: the counts of the whole draft and the lines to correct."""
    changes = Counter(item["change"] for item in drafted_changes(storage, rows))
    view = batch_view(storage, str(scope.account_id), batch, rows) or {}
    problems = view.pop("problems")
    view.pop("unchanged")
    return {
        **draft,
        "cards": {
            "new": changes["new"],
            "changed": changes["changed"],
            "unchanged": changes["unchanged"] + batch.unchanged,
        },
        "error_count": len(problems),
        "errors": problems[:MAX_ANSWERED_LINES],
        **view,
        "repeated": repeated,
        "proposals": proposal_views(stored_proposals(draft), rows),
    }


def _public(draft: Row, base_id: str) -> dict[str, Any]:
    return {
        "draft_id": str(draft["id"]) if draft.get("id") else None,
        "base_id": base_id,
        "revision": draft["revision"],
        "status": draft["status"],
        "proposals_jsonb": draft.get("proposals_jsonb"),
    }


def prepare_batch(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    file: PreparedFile,
    *,
    draft_id: str | None = None,
    expected_revision: int | None = None,
    via: str | None = None,
) -> dict[str, Any]:
    """Check every line and put the good ones into a new draft, or into the named one: that
    takes the version the lines were corrected for, so that they replace no newer work."""
    via = via or arrived_via(scope)
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=True)
        draft: Row | None = None
        request = f"file:{file.sha256}"
        if draft_id:
            draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
            require_seen_revision(expected_revision)
            require_open(draft, expected_revision)
        elif earlier := storage.draft_by_key(base_id, actor_of(scope)[1], request):
            if earlier["status"] in OPEN_STATUSES and earlier["revision"] == 1:
                rows = storage.draft_cards(str(earlier["id"]))
                batch = load_batch(storage, str(earlier["id"])) or Batch()
                view = _public(earlier, base_id)
                return _clean(_answer(storage, scope, view, rows, batch, repeated=True))
            storage.update_draft(str(earlier["id"]), {"idempotency_key": None})
        work = _Import(storage, scope, base, file, via=via, draft=draft)
        kept, batch = work.run()
        whole = list({**work.rows, **{str(row["card_id"]): row for row in kept}}.values())
        if len(whole) > MAX_CARDS_PER_DRAFT:
            message = f"At most {MAX_CARDS_PER_DRAFT} cards in a draft"
            raise _refuse("file", "too_many", message)
        if draft is None and not whole and not batch.problems:
            nothing = {"id": None, "revision": 0, "status": "nothing_to_change"}
            return _clean(_answer(work.storage, scope, _public(nothing, base_id), [], batch))
        if draft is None:
            made = create_draft(
                storage,
                scope,
                base,
                kept,
                via=via,
                idempotency_key=request,
                proposals=work.save.proposals,
                waiting=batch.problems,
            )
            draft_id, revision, status = made.draft_id, made.revision, made.status
        else:
            revision, status = touch_draft(
                storage, scope, draft, via, work.save.proposals, [*whole, *batch.problems]
            )
            store_cards(storage, str(draft_id), kept)
        storage.put_batch(str(draft_id), batch.stored())
        view = {
            "id": draft_id,
            "revision": revision,
            "status": status,
            "proposals_jsonb": work.save.proposals,
        }
        return _clean(_answer(work.storage, scope, _public(view, base_id), whole, batch))


def _clean(view: dict[str, Any]) -> dict[str, Any]:
    view.pop("proposals_jsonb", None)
    return view


def leave_out_lines(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    draft_id: str,
    lines: Sequence[int],
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Give up lines with errors, so that the rest of the file can be published."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.WRITE_DRAFT)
        draft = visible_draft(storage, scope, base_id, draft_id, lock=True)
        require_open(draft, expected_revision)
        batch = load_batch(storage, draft_id) or Batch()
        left = without_lines(batch, set(lines))
        rows = storage.draft_cards(draft_id)
        revision, status = touch_draft(
            storage,
            scope,
            draft,
            arrived_via(scope),
            stored_proposals(draft),
            [*rows, *left.problems],
        )
        storage.put_batch(draft_id, left.stored())
    return {
        "draft_id": draft_id,
        "revision": revision,
        "status": status,
        "error_count": len(left.problems),
    }


__all__ = [
    "MAX_FILE_BYTES",
    "PreparedFile",
    "leave_out_lines",
    "prepare_batch",
    "read_file",
]
