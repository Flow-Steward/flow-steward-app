"""The conditions of a list and of a search as SQL (ADR 0086 §7, §10)."""

from __future__ import annotations

from typing import Any

from core.application.knowledge_base.narrowing import CardFilter, CardSort, FieldFilter

#: Sort keys as text, so that one comparison continues any list from any row.
_SORT_KEYS: dict[str, str] = {
    "title": "lower(r.content_jsonb ->> 'title')",
    "updated": "to_char(r.published_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US')",
    "review_by": "COALESCE(NULLIF(r.content_jsonb ->> 'review_by', ''), '9999-12-31')",
}
#: The value of one field. The key is a parameter: a definition never becomes SQL.
_VALUE = "(r.fields_jsonb ->> %({name}_key)s::text)"
#: The type is checked by the value itself, because PostgreSQL may compute this for a card
#: of another type before it applies the filter by type.
_NUMBER = (
    "(CASE WHEN jsonb_typeof(r.fields_jsonb -> %({name}_key)s::text) = 'number' "
    "THEN (r.fields_jsonb ->> %({name}_key)s::text)::numeric END)"
)


def sort_key(sort: CardSort) -> tuple[str, str, dict[str, Any]]:
    """(expression, the type the last value is compared as, parameters). A card without
    the value comes last in both directions."""
    if not sort.field:
        return _SORT_KEYS[sort.name], "text", {}
    params = {"sort_key": sort.field}
    if sort.numeric:
        end = "-Infinity" if sort.descending else "Infinity"
        return f"COALESCE({_NUMBER.format(name='sort')}, '{end}'::numeric)", "numeric", params
    value = f"NULLIF({_VALUE.format(name='sort')}, '')"
    present, absent = ("1", "0") if sort.descending else ("0", "1")
    return f"COALESCE('{present}' || lower({value}), '{absent}')", "text", params


def _field_sql(item: FieldFilter, name: str) -> tuple[str, dict[str, Any]]:
    value, params = _VALUE.format(name=name), {f"{name}_key": item.key}
    if item.test == "contains":
        params[name] = item.value[0]
        return f" AND strpos(lower({value}), lower(%({name})s)) > 0", params
    if item.test == "is":
        params[name] = "true" if item.value[0] else "false"
        return f" AND {value} = %({name})s", params
    if item.test == "any_of":
        params[name] = list(item.value)
        held = f"r.fields_jsonb -> %({name}_key)s::text"
        # One choice is a string and several are a list; both are asked in the same way.
        return f" AND jsonb_exists_any({held}, %({name})s::text[])", params
    number = item.test == "numbers"
    left, cast = (_NUMBER.format(name=name), "numeric") if number else (value, "text")
    sql = ""
    for end, compare in zip(("from", "to"), (">=", "<="), strict=True):
        bound = item.value[0 if end == "from" else 1]
        if bound is not None:
            params[f"{name}_{end}"] = str(bound)
            sql += f" AND {left} {compare} %({name}_{end})s::{cast}"
    return sql, params


def narrow_sql(narrow: CardFilter | None) -> tuple[str, dict[str, Any]]:
    """Conditions on a card ``c`` and its revision ``r``."""
    if not narrow:
        return "", {}
    sql, params = "", {}
    if narrow.type_ids:
        sql += " AND r.type_id = ANY(%(type_ids)s::uuid[])"
        params["type_ids"] = list(narrow.type_ids)
    for name in ("category", "owner_user_id", "review_before", "text"):
        if value := getattr(narrow, name):
            sql += _LIST_FILTERS[name]
            params[name] = value
    if narrow.tags:
        sql += _LIST_FILTERS["tags"]
        params["tags"] = list(narrow.tags)
    if narrow.card_ids is not None:
        sql += " AND c.id = ANY(%(linked_ids)s::uuid[])"
        params["linked_ids"] = list(narrow.card_ids)
    if narrow.standard_type:
        sql += " AND r.standard_jsonb ->> 'type' = %(standard_type)s"
        params["standard_type"] = narrow.standard_type
    if narrow.marked:
        same = "=" if narrow.marked == "only" else "IS DISTINCT FROM"
        sql += f" AND r.standard_jsonb ->> 'absent' {same} 'marked'"
    for index, item in enumerate(narrow.fields):
        condition, values = _field_sql(item, f"field{index}")
        sql += condition
        params |= values
    return sql, params


_LIST_FILTERS: dict[str, str] = {
    # A branch with all below it, and every named tag, in any case.
    "category": """ AND public.knowledge_card_labels(r.content_jsonb)
        @> ARRAY['category:' || lower(%(category)s)]""",
    "tags": """ AND public.knowledge_card_labels(r.content_jsonb)
        @> ARRAY(SELECT 'tag:' || lower(tag) FROM unnest(%(tags)s::text[]) AS tag)""",
    "owner_user_id": " AND c.owner_user_id = %(owner_user_id)s",
    "review_before": """ AND r.content_jsonb ->> 'review_by' <> ''
        AND r.content_jsonb ->> 'review_by' < %(review_before)s""",
    "text": """ AND strpos(lower(concat_ws(E'\\n', r.content_jsonb ->> 'title',
        r.content_jsonb ->> 'description')), lower(%(text)s)) > 0""",
}
#: Joined to passages ``p``: published, in an active base the caller may read.
READABLE = """
    JOIN knowledge_cards c ON c.id = p.card_id AND c.published_revision = p.revision
    JOIN knowledge_card_revisions r ON r.card_id = p.card_id AND r.revision = p.revision
    JOIN knowledge_bases b ON b.id = p.base_id AND b.status = 'active'
     AND b.account_id = %(account_id)s AND b.audience = ANY(%(audiences)s)
     -- Said of the passage, so that PostgreSQL knows how many there are.
     AND (%(base_ids)s::uuid[] IS NULL OR p.base_id = ANY(%(base_ids)s::uuid[]))
"""


__all__ = ["READABLE", "narrow_sql", "sort_key"]
