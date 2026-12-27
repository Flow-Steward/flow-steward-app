"""The settings of a ``knowledge_base`` step. No import of the knowledge base itself, so that
every process that checks a workflow definition can use it.

Config (``override.knowledge_base``):

- ``action``: ``search``, ``get``, ``list``, ``compare``, ``save_draft``, ``publish`` or
  ``save_links``.
- ``base_ids``: the knowledge bases the step may use, as IDs and never as a value from the
  run. Search takes one or more, Save Links one or two, every other action exactly one.
- ``result_target``: state path that receives the result.
- Search: ``query``, ``filters``, ``limit``. Get: ``card_id`` or ``card_key``.
  List: ``filters``, ``sort``, ``limit``.
- Compare: ``records``, all rows of another system; ``sync_set``, a name for them;
  ``record_key``, the column that names a record; ``full_list``, whether a record that is
  missing is gone. ``compare_by`` names the columns that decide whether a record changed,
  otherwise the whole row does. ``seen`` is that of the Compare before, when the source is
  read in parts. ``earlier`` is the same list read a moment before: a record that differs
  there, such as a file somebody still writes, is left for the next run. ``as_of`` is when
  the source was like that: a run that comes late does not undo a newer state. A state is
  known once Save Draft took its comparison, also one in which nothing had changed.
  ``source_version`` goes with it and names that state, such as the full hash of a commit:
  of two states with one time the first one stays, and the other one is a conflict.
  ``replace_waiting`` says that the records are everything that differs from the published
  cards: what else waits in the draft was taken back and leaves it, without unpublishing.
- Save Draft of what Compare found: ``comparison``, its result, in the place of ``cards``;
  ``texts``, what a model wrote for the records, by the key of the record; ``completes``, the
  record of another Compare, such as a file, that this draft settles.
- Save Draft: ``cards``, a list of cards or of table rows; ``card`` then says which column
  goes to which part of the card, and ``entity_type`` names the type of every card.
  ``original`` keeps the file the rows came from as the original of every card: ``file`` is
  the file of the run, ``first_row`` its row that made the first card, or ``row`` the column
  with the number, ``page`` the column with the page, ``sheet`` the sheet and ``name`` the name
  the file has where it came from.
- Publish: ``draft``, the result of Save Draft.
- Save Links: ``links``, rows that were counted elsewhere, or a list of such results when they
  were read in parts; ``link``, the columns with the key of the first card (``from``), of the
  other card (``to``), the ``strength`` and the number of ``cases``; ``link_kind``, the kind of
  link by name. The other card is in the second base, or in the only one. ``min_strength``
  leaves out weaker links.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping
from typing import Any

SEARCH, GET, LIST = "search", "get", "list"
COMPARE, SAVE_DRAFT, PUBLISH = "compare", "save_draft", "publish"
SAVE_LINKS = "save_links"
READ_ACTIONS = (SEARCH, GET, LIST)
UPDATE_ACTIONS = (COMPARE, SAVE_DRAFT, PUBLISH, SAVE_LINKS)
ACTIONS = (*READ_ACTIONS, *UPDATE_ACTIONS)
#: One list of a run. A longer one is read in parts, each with its own filter.
MAX_LISTED = 1000
MAX_FOUND = 20
#: What later steps can pick from the result of each action.
_CHANGES = (("counts", "object"), ("cards", "array"))
RESULT_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    SEARCH: (("status", "text"), ("results", "array")),
    GET: (("card_id", "text"), ("title", "text"), ("description", "text"), ("fields", "object")),
    LIST: (("cards", "array"), ("total", "number"), ("complete", "boolean")),
    COMPARE: (
        ("counts", "object"),
        ("to_write", "array"),
        ("gone", "array"),
        ("taken_back", "array"),
        ("late", "boolean"),
        ("conflict", "boolean"),
        ("handled_version", "text"),
        ("seen", "array"),
        ("unfinished", "array"),
    ),
    SAVE_DRAFT: (
        ("status", "text"),
        ("draft_id", "text"),
        ("revision", "number"),
        ("kept", "array"),
        ("unknown_labels", "array"),
        ("taken_back", "array"),
        ("handled_version", "text"),
        *_CHANGES,
    ),
    PUBLISH: (("status", "text"), *_CHANGES),
    SAVE_LINKS: (("counts", "object"), ("unknown_keys", "array")),
}


def without_bases(override: Mapping[str, Any]) -> dict[str, Any]:
    """The settings of a step for a file: bases belong to this installation, so whoever
    imports the workflow chooses their own."""
    batch = override.get("batch")
    if isinstance(batch, Mapping) and isinstance(batch.get("steps"), list):
        steps = [
            {**step, "override": without_bases(step["override"])}
            if isinstance(step, Mapping) and isinstance(step.get("override"), Mapping)
            else step
            for step in batch["steps"]
        ]
        override = {**override, "batch": {**batch, "steps": steps}}
    config = override.get("knowledge_base")
    if not isinstance(config, Mapping):
        return dict(override)
    kept = {key: value for key, value in config.items() if key != "base_ids"}
    return {**override, "knowledge_base": {**kept, "base_ids": []}}


KNOWLEDGE_STEP_CONFIG_KEYS = frozenset(
    {
        "action",
        "as_of",
        "base_ids",
        "card",
        "card_id",
        "card_key",
        "cards",
        "compare_by",
        "comparison",
        "completes",
        "draft",
        "earlier",
        "entity_type",
        "filters",
        "full_list",
        "limit",
        "link",
        "link_kind",
        "links",
        "min_strength",
        "original",
        "query",
        "record_key",
        "records",
        "replace_waiting",
        "result_target",
        "seen",
        "sort",
        "source_version",
        "sync_set",
        "texts",
    }
)

#: Settings that may name a value of the run.
KNOWLEDGE_STEP_VALUES = (
    "query",
    "card_id",
    "card_key",
    "cards",
    "draft",
    "filters",
    "limit",
    "records",
    "sync_set",
    "seen",
    "earlier",
    "as_of",
    "source_version",
    "comparison",
    "texts",
    "completes",
    "original",
    "links",
    "min_strength",
)

#: What Save Draft needs to keep the file its rows came from.
ORIGINAL_KEYS = frozenset({"file", "first_row", "name", "page", "row", "sheet"})

#: The parts of a card a column can fill. ``fields`` has a mapping of its own.
CARD_PARTS = frozenset(
    {
        "card_key",
        "title",
        "description",
        "categories",
        "tags",
        "review_by",
        "valid_from",
        "valid_to",
    }
)
#: The columns of a counted link.
LINK_PARTS = ("from", "to", "strength", "cases")
#: What a model may write for a record. Everything else is copied from the source.
TEXT_PARTS = frozenset({"title", "description", "categories", "tags"})
_REQUIRED = {
    SEARCH: ("query",),
    COMPARE: ("records", "sync_set", "record_key"),
    SAVE_DRAFT: ("cards",),
    PUBLISH: ("draft",),
    SAVE_LINKS: ("links", "link_kind"),
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _is_id(value: Any) -> bool:
    try:
        return isinstance(value, str) and bool(uuid.UUID(value))
    except ValueError:
        return False


def _whole(value: Any, most: int) -> bool:
    """A number from the config, or a selector that is only known in the run."""
    if isinstance(value, str) and ("state." in value or "{{" in value):
        return True
    try:
        return not isinstance(value, bool) and 1 <= int(value) <= most
    except (TypeError, ValueError):
        return False


def _number(value: Any) -> bool:
    if isinstance(value, str) and "state." in value:
        return True
    try:
        return not isinstance(value, bool) and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def validate_knowledge_base_config(config: Mapping[str, Any], *, path_prefix: str) -> list[dict]:
    """Authoring issues for one ``knowledge_base`` step."""
    issues: list[dict] = []

    def issue(field: str, code: str, message: str) -> None:
        issues.append(
            {
                "code": f"workflow.step_knowledge_base_{code}",
                "message": message,
                "path": f"{path_prefix}.{field}",
                "severity": "error",
            }
        )

    action = _text(config.get("action"))
    if action not in ACTIONS:
        issue("action", "action_invalid", f"Choose an action: {', '.join(ACTIONS)}")
        return issues
    bases = config.get("base_ids")
    # A step without a base can be saved: an imported workflow has to choose one here. It
    # is not ready to run, see `knowledge_base.workflow_readiness`.
    if bases not in (None, []) and not (
        isinstance(bases, list) and all(_is_id(item) for item in bases)
    ):
        issue("base_ids", "base_invalid", "Name knowledge bases by their ID, not by a run value")
    elif action == SAVE_LINKS and len(bases or ()) > 2:
        issue("base_ids", "base_invalid", "Links connect cards of one or two knowledge bases")
    elif action not in {SEARCH, SAVE_LINKS} and len(bases or ()) > 1:
        issue("base_ids", "base_invalid", "This action uses exactly one knowledge base")
    if not _text(config.get("result_target")):
        issue("result_target", "result_target_missing", "Say where the result goes")
    for needed in _REQUIRED.get(action, ()):
        # An empty list of records is a value: nothing differs, or a long source was read.
        none = needed == "records" and config.get(needed) == []
        if not (config.get(needed) or none or (needed == "cards" and config.get("comparison"))):
            issue(needed, f"{needed}_missing", f"This action needs {needed}")
    if action == SAVE_LINKS:
        columns = config.get("link")
        columns = columns if isinstance(columns, Mapping) else {}
        for name in LINK_PARTS:
            if not _text(columns.get(name)):
                issue(f"link.{name}", "link_column_missing", f"Name the column with “{name}”")
        if config.get("min_strength") not in (None, "") and not _number(config["min_strength"]):
            issue("min_strength", "min_strength_invalid", "The least strength is a number")
    if action == COMPARE:
        if not isinstance(config.get("full_list"), bool):
            message = (
                "Say whether the records are the full list, true or false. From a full list a "
                "missing record unpublishes its card"
            )
            issue("full_list", "full_list_missing", message)
        if config.get("replace_waiting") not in (None, True, False):
            message = "Say true when what waits in the draft and is not among them was taken back"
            issue("replace_waiting", "replace_waiting_invalid", message)
        elif config.get("replace_waiting") and config.get("full_list"):
            message = "A full list already says what is gone, so leave out replace_waiting"
            issue("replace_waiting", "replace_waiting_invalid", message)
        if bool(_text(config.get("as_of"))) != bool(_text(config.get("source_version"))):
            missing = "source_version" if _text(config.get("as_of")) else "as_of"
            message = (
                "Give as_of and source_version together: the time of the source, and what names "
                "that state of it, such as the full hash of a commit"
            )
            issue(missing, f"{missing}_missing", message)
        columns = config.get("compare_by")
        if columns not in (None, []) and not (
            isinstance(columns, list) and all(isinstance(item, str) and item for item in columns)
        ):
            issue("compare_by", "compare_by_invalid", "Name columns in a list")
    if action == SAVE_DRAFT and not config.get("comparison"):
        for name in ("texts", "completes"):
            if config.get(name):
                issue(name, f"{name}_invalid", f"Only a draft of a comparison has {name}")
    elif action == SAVE_DRAFT and config.get("cards"):
        issue("cards", "cards_invalid", "Give the comparison or cards, not both")
    if action == GET and bool(_text(config.get("card_id"))) == bool(_text(config.get("card_key"))):
        issue("card_id", "card_missing", "Name one card, by card_id or by card_key")
    if action in {SEARCH, LIST} and config.get("limit") not in (None, ""):
        most = MAX_FOUND if action == SEARCH else MAX_LISTED
        if not _whole(config["limit"], most):
            issue("limit", "limit_invalid", f"The limit is a number from 1 to {most}")
    if action == SAVE_DRAFT and config.get("original") not in (None, {}):
        original = config["original"]
        if not isinstance(original, Mapping) or set(original) - ORIGINAL_KEYS:
            issue(
                "original",
                "original_invalid",
                "An original has a file, its name, a row, a page and a sheet",
            )
        elif not _text(original.get("file")):
            issue("original.file", "original_invalid", "Say which file of the run to keep")
        elif original.get("first_row") not in (None, "") and not _whole(
            original["first_row"], 10_000_000
        ):
            issue("original.first_row", "original_invalid", "A row is a number from 1")
    if action == SAVE_DRAFT and config.get("card") not in (None, {}):
        card = config["card"]
        if not isinstance(card, Mapping) or not isinstance(card.get("fields") or {}, Mapping):
            issue("card", "card_invalid", "Say which column goes to which part of the card")
        else:
            for name in sorted(set(card) - CARD_PARTS - {"fields"}):
                issue(f"card.{name}", "card_part_unknown", "A card has no such part")
    return issues


__all__ = [
    "ACTIONS",
    "CARD_PARTS",
    "COMPARE",
    "GET",
    "KNOWLEDGE_STEP_CONFIG_KEYS",
    "LINK_PARTS",
    "LIST",
    "MAX_LISTED",
    "ORIGINAL_KEYS",
    "PUBLISH",
    "READ_ACTIONS",
    "RESULT_FIELDS",
    "SAVE_DRAFT",
    "SAVE_LINKS",
    "SEARCH",
    "TEXT_PARTS",
    "UPDATE_ACTIONS",
    "validate_knowledge_base_config",
    "without_bases",
]
