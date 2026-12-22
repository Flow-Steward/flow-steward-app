"""Bring the folder of a system description into a base, and back (ADR 0086 §5).

An import never publishes. It shows what is new, changed, the same or no longer in the
folder, and then makes one draft of it. The key of a card, such as ``entity.booking``,
says which card it is: a renamed thing with the same key is the same card.
"""

from __future__ import annotations

import base64
import binascii
import io
import zipfile
from collections.abc import Mapping, Sequence
from typing import Any

from core.application.knowledge_base.access import Action
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.draft_saving import create_draft, prepare_cards
from core.application.knowledge_base.drafts import OPEN_STATUSES
from core.application.knowledge_base.models import BaseKind, FieldError, validation_failed
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import (
    KEPT,
    MARKED,
    SYSTEM_PREFIX,
    is_marked,
    linked_keys,
    standard_of,
)
from core.application.knowledge_base.system_standard import (
    ERROR,
    MANIFEST_FILE,
    MAX_FILE,
    DescribedCard,
    Description,
    Problem,
    card_standard,
    load_standards,
    read_description,
    write_description,
)
from core.application.management.scope import ScopeContext

VIA = "import"
#: One unfinished import per author and base; the next one takes its place.
_DRAFT_KEY = "system-description"
MAX_ARCHIVE = 20_000_000
MAX_UNPACKED = 50_000_000


def _refused(path: str, code: str, message: str) -> Exception:
    return validation_failed([FieldError(path, code, message)], code="knowledge_import_invalid")


def unpack(archive: str) -> dict[str, str]:
    """The cards and the manifest of a ZIP file, sent as base64. Nothing else is read."""
    try:
        content = base64.b64decode(archive, validate=True)
        if len(content) > MAX_ARCHIVE:
            raise _refused("archive", "too_long", f"At most {MAX_ARCHIVE // 1_000_000} MB")
        with zipfile.ZipFile(io.BytesIO(content)) as opened:
            wanted = [
                item
                for item in opened.infolist()
                if item.filename.endswith((MANIFEST_FILE, ".md")) and not item.is_dir()
            ]
            too_big = [item.filename for item in wanted if item.file_size > 4 * MAX_FILE]
            if too_big or sum(item.file_size for item in wanted) > MAX_UNPACKED:
                raise _refused("archive", "too_long", "The files in the archive are too large")
            files = {}
            for item in wanted:
                with opened.open(item) as file:
                    # The stated size may lie, so no more than that is ever unpacked.
                    files[item.filename] = file.read(item.file_size).decode("utf-8")
            return files
    except (binascii.Error, zipfile.BadZipFile, UnicodeDecodeError, NotImplementedError) as error:
        raise _refused("archive", "unreadable", "This is not a readable ZIP file") from error
    except RuntimeError as error:
        # A ZIP file with a password.
        raise _refused("archive", "unreadable", "This ZIP file cannot be opened") from error


def _same_system(description: Description, base: Row, current: Row | None) -> list[Problem]:
    """A base holds the description of one system in one environment."""
    if base["kind"] != BaseKind.SYSTEM:
        message = "This base does not hold the description of a system. Choose or create one"
        return [Problem("", "", "not_a_system_base", message)]
    if current is None or not description.manifest:
        return []
    known = current["standard_jsonb"]["manifest"]
    problems = []
    for name, before in (
        ("system", str(current["card_key"])),
        ("environment", str(known.get("environment") or "")),
    ):
        now = str(description.manifest.get(name) or "")
        if now and now != before:
            message = f"This base describes {before}, and the folder {now}. Use another base for it"
            problems.append(Problem(MANIFEST_FILE, name, "second_system", message))
    return problems


def _own_links(row: Row, ids: Mapping[str, str]) -> list[dict[str, str]]:
    """The links people made. Those the described values make follow the new values."""
    made = {(kind, ids.get(key)) for kind, key in linked_keys(row["standard_jsonb"])}
    return [
        item
        for item in row["content_jsonb"].get("relations") or ()
        if (item["kind"], item["card_id"]) not in made
    ]


def _content(row: Row | None, ids: Mapping[str, str]) -> dict[str, Any]:
    """What a published card says beside its description; an import never touches it."""
    if row is None:
        return {}
    content = {key: value for key, value in row["content_jsonb"].items() if key != "entity_type"}
    return {**content, "relations": _own_links(row, ids)}


def _described(
    description: Description, card: DescribedCard, row: Row | None, ids: Mapping[str, str]
) -> dict[str, Any]:
    assert description.standard is not None
    card_type = description.standard.type_of(card.key)
    assert card_type is not None
    standard = card_standard(description.standard, card, description.manifest)
    return {
        **_content(row, ids),
        "card_key": card.key,
        "title": card.title,
        "description": card.text,
        # A field the folder does not have any more is emptied, not kept.
        "standard": {
            **standard,
            "fields": {item.key: card.values.get(item.key) for item in card_type.fields},
            "absent": "",
        },
    }


def _marked(row: Row, ids: Mapping[str, str]) -> dict[str, Any]:
    return {
        **_content(row, ids),
        "card_key": row["card_key"],
        "standard": {"absent": MARKED},
    }


def _entry(key: str, title: str, change: str, row: Row | None = None) -> dict[str, Any]:
    return {
        "card_key": key,
        "title": title,
        "type": key.partition(".")[0],
        "change": change,
        # The folder would replace what somebody corrected here since the last import.
        "corrected_here": change == "changed" and (row or {}).get("arrived_via") == "interface",
    }


_ORDER = ("new", "changed", "absent", "kept", "unchanged")


def _compare(
    storage: KnowledgeStorage, scope: ScopeContext, base: Row, description: Description
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Every card with what the import does to it, and the rows of the draft."""
    published = {str(row["card_key"]): row for row in storage.published(str(base["id"]))}
    ids = {key: str(row["card_id"]) for key, row in published.items()}
    raws = [
        _described(description, card, published.get(card.key), ids) for card in description.cards
    ]
    named = {card.key for card in description.cards}
    gone = {
        key: row
        for key, row in published.items()
        if key not in named and standard_of(row["standard_jsonb"])
    }
    marking = {key for key, row in gone.items() if not row["standard_jsonb"].get("absent")}
    raws += [_marked(gone[key], ids) for key in sorted(marking)]
    rows = {str(row["card_key"]): row for row in prepare_cards(storage, scope, base, raws, via=VIA)}
    entries = [
        _entry(card.key, card.title, str(rows[card.key]["change"]), published.get(card.key))
        for card in description.cards
    ]
    entries += [
        _entry(
            key,
            str(row["content_jsonb"].get("title") or ""),
            "kept" if row["standard_jsonb"].get("absent") == KEPT else "absent",
        )
        for key, row in gone.items()
    ]
    entries.sort(key=lambda item: (_ORDER.index(item["change"]), item["card_key"]))
    drafted = [row for row in rows.values() if row["change"] != "unchanged"]
    if drafted:
        # The manifest is on the card of the system, so it goes with every publication.
        system = rows[str(description.manifest["system"])]
        drafted = [system, *(row for row in drafted if row is not system)]
    return entries, drafted


def _unfinished(storage: KnowledgeStorage, scope: ScopeContext, base: Row) -> Row | None:
    draft = storage.draft_by_key(str(base["id"]), actor_of(scope)[1], _DRAFT_KEY)
    return draft if draft and draft["status"] in OPEN_STATUSES else None


def _replace_unfinished(storage: KnowledgeStorage, scope: ScopeContext, base: Row) -> None:
    earlier = storage.draft_by_key(str(base["id"]), actor_of(scope)[1], _DRAFT_KEY)
    if earlier is None:
        return
    values: dict[str, Any] = {"idempotency_key": None}
    if earlier["status"] in OPEN_STATUSES:
        values["status"] = "discarded"
        storage.delete_draft_cards(str(earlier["id"]))
    storage.update_draft(str(earlier["id"]), values)


def import_system(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    files: Mapping[str, str] | None = None,
    archive: str = "",
    save: bool = False,
) -> dict[str, Any]:
    """What the folder would change in the base; with ``save``, the draft of it as well.
    A folder with errors is described and never saved."""
    description = read_description(unpack(archive) if archive else files or {})
    with session() as storage:
        base, _allowed = open_base(storage, scope, base_id, Action.WRITE_DRAFT, lock=save)
        current = storage.system_card(base_id)
        problems = [*description.problems, *_same_system(description, base, current)]
        ready = bool(description.cards) and not any(item.level == ERROR for item in problems)
        entries, rows = _compare(storage, scope, base, description) if ready else ([], [])
        if save and not ready:
            raise validation_failed(
                [
                    FieldError(f"{item.file} {item.field}".strip(), item.code, item.message)
                    for item in problems
                    if item.level == ERROR
                ],
                code="knowledge_import_invalid",
            )
        unfinished = _unfinished(storage, scope, base)
        draft = None
        if save and rows:
            _replace_unfinished(storage, scope, base)
            draft = create_draft(storage, scope, base, rows, via=VIA, idempotency_key=_DRAFT_KEY)
    return {
        "ready": ready,
        "standard": description.standard.id if description.standard else "",
        "manifest": description.manifest,
        "problems": [item.view() for item in problems],
        "upgrade": [item.view() for item in description.upgrade],
        "cards": entries,
        "to_save": len(rows),
        "replaces_draft": unfinished["id"] if unfinished and not draft else None,
        "draft_id": draft.draft_id if draft else None,
    }


def folder_archive(rows: Sequence[Row]) -> tuple[str, bytes]:
    """(file name, ZIP file) with the description that the published cards hold. A card
    whose subject the system no longer has is left out."""
    system = next((row for row in rows if (row["standard_jsonb"] or {}).get("manifest")), None)
    if system is None:
        raise validation_failed(
            [FieldError("format", "not_found", "This base has no description of a system yet")],
            code="knowledge_export_invalid",
        )
    manifest = system["standard_jsonb"]["manifest"]
    standard = load_standards()[system["standard_jsonb"]["version"]]
    cards = [
        DescribedCard(
            str(row["card_key"]),
            str(row["content_jsonb"].get("title") or ""),
            str(row["content_jsonb"].get("description") or ""),
            row["standard_jsonb"].get("fields") or {},
        )
        for row in rows
        if standard_of(row["standard_jsonb"]) and not is_marked(row["standard_jsonb"])
    ]
    name = str(system["card_key"]).removeprefix(SYSTEM_PREFIX)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in write_description(standard, manifest, cards).items():
            # A fixed time: the same description is the same file.
            archive.writestr(zipfile.ZipInfo(f"{name}/{path}", (1980, 1, 1, 0, 0, 0)), text)
    return f"{name}.zip", out.getvalue()


__all__ = ["VIA", "folder_archive", "import_system", "unpack"]
